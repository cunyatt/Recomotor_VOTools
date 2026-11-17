"""Opisto y Ecooparts: funciones extraídas del núcleo, servicios y pantallas. Sin red."""

import contextlib

import pytest

import src.flujos.marcar_enviado as me
import src.flujos.subir_factura as sf
import src.flujos.subir_factura_ecooparts as sfe
import recomotor_conectors.marketplaces.ecooparts.client as ec
import recomotor_conectors.marketplaces.opisto.client as oc
from vo_tools import lote
from vo_tools.ecooparts import service as s_ec
from vo_tools.ecooparts.widget import EcoopartsWidget
from vo_tools.opisto import service as s_op
from vo_tools.opisto.widget import OpistoWidget
from vo_tools.ui import lote as lote_ui

_nulo = lambda *a, **k: contextlib.nullcontext(None)  # noqa: E731


def _ped_op(pid="32050959", statut="Commande", cliente="TALLERES PRUEBA"):
    return oc.PedidoLigero(id=pid, cliente=cliente, num_order="N1", total="120,50",
                           fecha="2026-11-02", statut=statut, statut_livraison="")


# --- Núcleo: _subir_factura_pedido (Opisto) ------------------------------------

@pytest.fixture
def opisto_falso(monkeypatch):
    estado = {"statuts": ["Commande", "CommandeTraitee"], "llamadas": [], "id": "32050959"}
    monkeypatch.setattr(sf, "_resolver_venta_y_pdf", lambda pid: (b"%PDF", "FV-26-001.pdf"))
    monkeypatch.setattr(oc, "get_commande", lambda s, c, oid, casse: object())

    def resumen(_commande):
        return {"id": estado["id"], "statut": estado["statuts"].pop(0)}

    monkeypatch.setattr(oc, "commande_resumen", resumen)
    monkeypatch.setattr(oc, "add_invoice", lambda *a: estado["llamadas"].append("add") or "D1")
    monkeypatch.setattr(oc, "get_frais_contre_remboursement", lambda s, c: "17")
    monkeypatch.setattr(oc, "mutar_commande_para_factura", lambda c, duplicate_invoice_id, **kw: c)
    monkeypatch.setattr(oc, "construir_peticion_alter_commande", lambda c: b"<xml/>")
    monkeypatch.setattr(oc, "alter_commande", lambda *a: estado["llamadas"].append("alter"))
    monkeypatch.setattr(oc, "liberar_commande_silencioso",
                        lambda *a: estado["llamadas"].append("liberar"))
    return estado


def _subir(**kw):
    return sf._subir_factura_pedido(None, None, 6245, "32050959", log=lambda t: None, **kw)


def test_subir_factura_pedido_ok_sube_confirma_y_libera(opisto_falso):
    assert _subir() == ("ok", "FV-26-001.pdf subida; pedido tramitado.")
    assert opisto_falso["llamadas"] == ["add", "alter", "liberar"]


def test_subir_factura_pedido_ya_tramitado_no_toca_nada(opisto_falso):
    opisto_falso["statuts"] = ["CommandeTraitee"]
    resultado, _ = _subir()
    assert resultado == "omitido" and opisto_falso["llamadas"] == ["liberar"]


def test_subir_factura_pedido_respuesta_vacia_es_fallo(opisto_falso):
    opisto_falso["id"] = ""
    assert _subir()[0] == "fallo" and "add" not in opisto_falso["llamadas"]


def test_subir_factura_pedido_sin_confirmar_estado_final(opisto_falso):
    opisto_falso["statuts"] = ["Commande", "Commande"]
    assert _subir()[0] == "no_verificado"


def test_subir_factura_pedido_simulacion_no_sube(opisto_falso):
    assert _subir(dry_run=True)[0] == "simulado"
    assert opisto_falso["llamadas"] == ["liberar"]


def test_subir_factura_pedido_no_sube_pdf_si_no_se_puede_tramitar(opisto_falso, monkeypatch):
    """API 3.12 (17/11/2026): sin Casse.FraisContreRemboursement el Commande no se
    puede construir. Antes se subía el PDF y luego fallaba: PDF huérfano en Opisto."""
    def inseguro(c, duplicate_invoice_id, **kw):
        raise oc.AlterCommandeInseguroError("No se encontró Casse.FraisContreRemboursement")

    monkeypatch.setattr(oc, "mutar_commande_para_factura", inseguro)
    resultado, detalle = _subir()
    assert resultado == "fallo" and "FraisContreRemboursement" in detalle
    assert opisto_falso["llamadas"] == ["liberar"]  # ni add_invoice ni AlterCommande


def test_subir_factura_pedido_error_libera_igualmente(opisto_falso, monkeypatch):
    def peta(pid):
        raise RuntimeError("VO caído")

    monkeypatch.setattr(sf, "_resolver_venta_y_pdf", peta)
    assert _subir() == ("fallo", "VO caído")
    assert opisto_falso["llamadas"] == ["liberar"]


# --- Núcleo: envíos de Opisto ---------------------------------------------------

def test_clasificar_envio_opisto_reembolsado_es_cancelar(monkeypatch):
    monkeypatch.setattr(me, "_buscar_seguimiento_en_vo",
                        lambda s, c, oid: {"id_referencia_plataforma": "REF9"})
    c = me._clasificar_envio_opisto(None, None, None, 6245, _ped_op(statut="Remboursement"))
    assert c.modo == "cancelar" and c.datos["id_referencia_plataforma"] == "REF9"


@pytest.mark.parametrize("datos_opisto, datos_vo, modo", [
    ({"transportista": "DHL", "num_seguimiento": "1", "id_referencia_plataforma": "R"}, None, "enviar"),
    ({}, {"transportista": "DHL", "num_seguimiento": "2", "id_referencia_plataforma": "R"}, "enviar"),
    ({}, {"cancelado": True, "id_referencia_plataforma": "R"}, "cancelar"),
    ({}, None, "sin_seguimiento"),
])
def test_clasificar_envio_opisto(monkeypatch, datos_opisto, datos_vo, modo):
    liberados = []
    monkeypatch.setattr(oc, "get_commande", lambda *a: object())
    monkeypatch.setattr(oc, "extraer_datos_envio", lambda c: datos_opisto)
    monkeypatch.setattr(oc, "liberar_commande_silencioso", lambda *a: liberados.append(1))
    monkeypatch.setattr(me, "_buscar_seguimiento_en_vo", lambda *a: datos_vo)
    monkeypatch.setattr(me, "_almacen_estado_txt", lambda *a: "Almacén: EMBALADO")
    c = me._clasificar_envio_opisto(None, None, None, 6245, _ped_op())
    assert c.modo == modo and liberados == [1]
    if modo == "sin_seguimiento":
        assert c.aviso == "Almacén: EMBALADO"


def test_clasificar_envio_opisto_error_de_consulta_es_fallo(monkeypatch):
    def peta(*a):
        raise RuntimeError("Opisto 500")

    monkeypatch.setattr(oc, "get_commande", peta)
    c = me._clasificar_envio_opisto(None, None, None, 6245, _ped_op())
    assert c.modo == "fallo" and "Opisto 500" in c.error


def test_actualizar_estado_opisto_envia_3_o_cancela_5(monkeypatch):
    llamadas = []
    monkeypatch.setattr(oc, "actualizar_estado_enviado_pro",
                        lambda cli, tok, oid, **kw: llamadas.append((oid, kw)))
    datos = {"transportista": "DHL", "num_seguimiento": "T1", "id_referencia_plataforma": "R1"}
    me._actualizar_estado_opisto(None, "TOK", me._ClasifOpisto(_ped_op(), "enviar", datos))
    me._actualizar_estado_opisto(None, "TOK", me._ClasifOpisto(
        _ped_op("2"), "cancelar", {"id_referencia_plataforma": "R2"}))
    assert llamadas[0] == (32050959, {"external_id": "R1", "carrier_name": "DHL",
                                      "tracking_number": "T1", "shipping_status": 3})
    assert llamadas[1] == (2, {"external_id": "R2", "carrier_name": "",
                               "tracking_number": "", "shipping_status": 5})


# --- Servicio Opisto --------------------------------------------------------------

@pytest.fixture
def opisto_sesion(monkeypatch):
    class Sesion:
        casse_id = "6245"

    monkeypatch.setattr(oc, "SesionOpisto", Sesion)
    monkeypatch.setattr(s_op.vc, "SesionVO", lambda: None)


def test_opisto_subir_facturas_mapea_resultados(opisto_sesion, monkeypatch):
    respuestas = {"1": ("ok", "subida"), "2": ("omitido", "Ya tiene Statut='X'"),
                  "3": ("fallo", "VO caído")}
    monkeypatch.setattr(sf, "_subir_factura_pedido",
                        lambda s, c, casse, pid, dry_run, log: respuestas[pid])
    with pytest.raises(lote.ConfirmacionRequeridaError):
        s_op.subir_facturas([_ped_op("1")])
    res = s_op.subir_facturas([_ped_op("1"), _ped_op("2"), _ped_op("3")], confirmado=True)
    assert [(r.clave, r.estado) for r in res] == [("1", "OK"), ("2", "OK"), ("3", "ERROR")]
    assert "Ya estaba tramitado" in res[1].detalle


def test_opisto_procesar_envios_simulacion_no_autentica(opisto_sesion, monkeypatch):
    monkeypatch.setattr(oc, "auth_opisto_pro", lambda cli: pytest.fail("no debía autenticar"))
    c = me._ClasifOpisto(_ped_op(), "enviar", {})
    assert [r.estado for r in s_op.procesar_envios([c], dry_run=True)] == ["SIMULADO"]


def test_opisto_procesar_envios_sigue_tras_un_error(opisto_sesion, monkeypatch):
    monkeypatch.setattr(oc, "auth_opisto_pro", lambda cli: "TOK")

    def actualizar(cli, tok, c):
        if c.pedido.id == "1":
            raise oc.SesionOpistoError("401")

    monkeypatch.setattr(me, "_actualizar_estado_opisto", actualizar)
    clasifs = [me._ClasifOpisto(_ped_op("1"), "enviar"), me._ClasifOpisto(_ped_op("2"), "cancelar"),
               me._ClasifOpisto(_ped_op("3"), "sin_seguimiento")]
    res = s_op.procesar_envios(clasifs, confirmado=True)
    assert [(r.clave, r.estado) for r in res] == [("1", "ERROR"), ("2", "OK")]
    assert res[1].detalle == "Marcado como cancelado."


# --- Núcleo: Ecooparts --------------------------------------------------------------

def _ped_ec(cp="EP14320423505"):
    return ec.PedidoEcooparts(idpedido="282772", codigo_pedido=cp, idestado=2, empresa="ACME",
                              fecha_alta="", pago="", total="")


def _clasif_ec(mode="enviado_normal", cp="EP14320423505", codis=()):
    return me._Clasif(cp, pedido_ec=_ped_ec(cp), mode=mode, codis_cancelats=list(codis),
                      piezas_ec={k: f"P{k}" for k in codis},
                      idvend_per_codi={k: f"V{k}" for k in codis},
                      transportista="DHL", tracking="T1", tracking_url="u")


@pytest.fixture
def ec_falso(monkeypatch):
    orden, audit = [], []
    monkeypatch.setattr(me, "_subir_factura_antes_envio",
                        lambda *a: orden.append("factura") or ("FV.pdf pujada", True))
    monkeypatch.setattr(ec, "marcar_enviado", lambda *a, **k: orden.append("enviado"))
    monkeypatch.setattr(ec, "marcar_rotura_stock", lambda *a, **k: orden.append(f"rotura:{a[3]}"))
    monkeypatch.setattr(ec, "marcar_sin_transporte", lambda *a, **k: orden.append("sin_transporte"))
    monkeypatch.setattr(me, "_comprovar_final", lambda *a: "")
    monkeypatch.setattr(me, "_audit_log", audit.append)
    return orden, audit


def test_ejecutar_envio_normal_factura_antes_y_audita_origen(ec_falso):
    orden, audit = ec_falso
    assert me._ejecutar_envio_ec(None, None, None, None, _clasif_ec(), origen="app") == \
        ("FV.pdf pujada", "")
    assert orden == ["factura", "enviado"]
    assert audit[0] == {"accio": "enviado_normal", "pedido": "EP14320423505",
                        "resultat": "OK", "origen": "app"}


def test_ejecutar_envio_parcial_cancela_piezas_y_no_sube_factura(ec_falso):
    orden, _ = ec_falso
    me._ejecutar_envio_ec(None, None, None, None, _clasif_ec("rotura_parcial", codis=["A"]))
    assert orden == ["rotura:PA", "enviado"]


def test_ejecutar_envio_error_audita_y_relanza(ec_falso, monkeypatch):
    _, audit = ec_falso

    def peta(*a, **k):
        raise ec.EcoopartsError("500")

    monkeypatch.setattr(ec, "marcar_enviado", peta)
    with pytest.raises(ec.EcoopartsError):
        me._ejecutar_envio_ec(None, None, None, None, _clasif_ec())
    assert audit[-1]["resultat"] == "ERROR" and "origen" not in audit[-1]


def test_ejecutar_rotura_total_pieza_con_error_no_deja_sin_transporte(ec_falso, monkeypatch):
    orden, audit = ec_falso

    def rotura(s, c, idp, idprod, idvend, **k):
        if idprod == "PB":
            raise ec.RoturaStockError("rebutjat")
        orden.append(f"rotura:{idprod}")

    monkeypatch.setattr(ec, "marcar_rotura_stock", rotura)
    errs = me._ejecutar_rotura_total_ec(None, None, _clasif_ec("rotura_total", codis=["A", "B"]))
    assert errs == [("B", "rebutjat")]
    assert "sin_transporte" not in orden and audit[-1]["resultat"] == "ERROR_PARCIAL"


def test_ejecutar_rotura_total_ok(ec_falso):
    orden, audit = ec_falso
    assert me._ejecutar_rotura_total_ec(None, None, _clasif_ec("rotura_total", codis=["A"])) == []
    assert orden == ["rotura:PA", "sin_transporte"] and audit[-1]["resultat"] == "OK"


# --- Servicio Ecooparts ------------------------------------------------------------

@pytest.fixture
def ec_sesion(monkeypatch):
    monkeypatch.setattr(s_ec.vc, "SesionVO", lambda: None)
    monkeypatch.setattr(ec, "SesionEcooparts", lambda: None)
    monkeypatch.setattr(ec, "make_client", _nulo)


def test_ec_procesar_envios_enruta_y_marca_no_verificado(ec_sesion, monkeypatch):
    monkeypatch.setattr(me, "_ejecutar_envio_ec",
                        lambda *a, origen: ("FV.pdf pujada", "⚠ REVISAR"))
    monkeypatch.setattr(me, "_ejecutar_rotura_total_ec", lambda *a, origen: [])
    clasifs = [_clasif_ec(), _clasif_ec("rotura_total", "EP2", ["A"]),
               me._Clasif("EP3", mode="avisar", aviso="x")]
    with pytest.raises(lote.ConfirmacionRequeridaError):
        s_ec.procesar_envios(clasifs)
    res = s_ec.procesar_envios(clasifs, confirmado=True)
    assert [(r.clave, r.estado) for r in res] == [("EP14320423505", "NO_VERIFICADO"),
                                                  ("EP2", "OK")]
    assert "REVISAR" in res[0].detalle and "Factura: FV.pdf pujada" in res[0].detalle


def _cf(cp):
    return sfe._ClasifFactura(cp, "1" + cp[-1], factura_id="9", nombre_pdf=f"{cp}.pdf",
                              transportista="DHL", tracking="T")


@pytest.fixture
def ec_facturas(ec_sesion, monkeypatch):
    audit = []
    monkeypatch.setattr(sfe, "_audit_log", audit.append)
    return audit


def test_ec_subir_facturas_para_si_no_se_puede_restaurar(ec_facturas, monkeypatch):
    def pujar(s, c, sv, cv, cl):
        if cl.codigo == "EP2":
            raise sfe.PostPujadaError("EP2 a Pagado: restaurar DHL/T")
        return 1234

    monkeypatch.setattr(sfe, "_pujar_i_restaurar", pujar)
    res = s_ec.subir_facturas([_cf("EP1"), _cf("EP2"), _cf("EP3")], confirmado=True)
    assert [(r.clave, r.estado) for r in res] == [("EP1", "OK"), ("EP2", "ERROR"), ("EP3", "OMITIDO")]
    assert "LOTE DETENIDO" in res[1].detalle
    assert [a["resultat"] for a in ec_facturas] == ["OK", "ERROR_SENSE_RESTAURAR"]


def test_ec_subir_facturas_para_tras_3_errores_seguidos(ec_facturas, monkeypatch):
    def pujar(*a):
        raise ec.EcoopartsError("500")

    monkeypatch.setattr(sfe, "_pujar_i_restaurar", pujar)
    res = s_ec.subir_facturas([_cf(f"EP{i}") for i in range(1, 6)], confirmado=True)
    assert [r.estado for r in res] == ["ERROR"] * 3 + ["OMITIDO"] * 2


def test_ec_clasificar_facturas_solo_los_que_no_tienen(ec_sesion, monkeypatch):
    enviados = [_ped_ec("EP1"), _ped_ec("EP2"), _ped_ec("EP3")]
    limites = []
    monkeypatch.setattr(ec, "listar_pedidos_por_estado",
                        lambda s, c, estado, max_rows: limites.append(max_rows) or enviados)

    # EP1 ya tiene, EP2 no, EP3 falla al comprobar.
    llamadas = iter([True, False, ec.EcoopartsError("timeout")])

    def tiene_seq(s, c, idpedido):
        r = next(llamadas)
        if isinstance(r, Exception):
            raise r
        return r

    monkeypatch.setattr(ec, "tiene_factura", tiene_seq)
    monkeypatch.setattr(sfe, "_clasificar", lambda s, c, sv, cv, cp, idp: _cf(cp))
    res = s_ec.clasificar_facturas(limite=0)
    assert limites == [sfe._LIMITE_MAXIM]
    assert [(c.codigo, c.mode) for c in res] == [("EP3", "fallo"), ("EP2", "a_pujar")]


# --- Pantallas ------------------------------------------------------------------

def test_opisto_tiene_tres_pestanas_y_lotes_separados(pantalla_lote, monkeypatch):
    w = pantalla_lote(OpistoWidget)
    assert [w.pestanas.tabText(i) for i in range(w.pestanas.count())] == [
        "Facturas", "Envíos", "Para preparar"]
    datos = {"transportista": "DHL", "num_seguimiento": "T", "id_referencia_plataforma": "R"}
    clasifs = [me._ClasifOpisto(_ped_op("1"), "enviar", datos),
               me._ClasifOpisto(_ped_op("2"), "cancelar", {"id_referencia_plataforma": "R"}),
               me._ClasifOpisto(_ped_op("3"), "sin_seguimiento", aviso="Almacén: EMBALADO")]
    monkeypatch.setattr(s_op, "clasificar_envios", lambda: clasifs)
    procesados = []
    monkeypatch.setattr(s_op, "procesar_envios",
                        lambda sel, *, confirmado, dry_run: procesados.append([c.pedido.id for c in sel])
                        or [lote.Resultado(c.pedido.id, "OK") for c in sel])
    titulos = []

    def confirmar(parent, titulo, texto):
        titulos.append(titulo)
        return titulo == "Lote ENVIADOS"  # no a los cancelados

    monkeypatch.setattr(lote_ui, "confirmar", confirmar)
    w.envios.consultar()
    assert [s.valor() for s in w.envios.stats] == ["1", "1", "1", "0"]
    w.envios.marcar()
    assert titulos == ["Lote ENVIADOS", "Lote CANCELADOS"]
    assert procesados == [["1"]]
    assert w.envios.btn_marcar.isEnabled()  # quedan los cancelados


def test_ecooparts_facturas_pasa_el_limite_y_permite_reintentar_no_procesados(
        pantalla_lote, monkeypatch):
    w = pantalla_lote(EcoopartsWidget)
    assert w.pestanas.tabText(1) == "Facturas de enviados"
    pantalla = w.facturas
    pantalla.selector_limite.setCurrentIndex(2)  # «Todos»
    limites = []
    monkeypatch.setattr(s_ec, "clasificar_facturas",
                        lambda limite: limites.append(limite) or [_cf("EP1"), _cf("EP2")])
    monkeypatch.setattr(s_ec, "subir_facturas",
                        lambda sel, *, confirmado, dry_run: [
                            lote.Resultado("EP1", "ERROR", "LOTE DETENIDO"),
                            lote.Resultado("EP2", "OMITIDO", "Lote detenido")])
    monkeypatch.setattr(lote_ui, "confirmar", lambda *a: True)
    pantalla.consultar()
    assert limites == [0]
    pantalla.marcar()
    assert pantalla.tabla.valor(1, pantalla.COL_ESTADO) == "No procesado"
    assert [c.codigo for c in pantalla.pendientes_de_procesar()] == ["EP2"]
    assert "sin procesar" in pantalla.info.texto()


def test_ecooparts_rotura_pide_confirmacion_irreversible(pantalla_lote, monkeypatch):
    w = pantalla_lote(EcoopartsWidget)
    monkeypatch.setattr(s_ec, "clasificar_envios",
                        lambda: [_clasif_ec(), _clasif_ec("rotura_total", "EP2", ["A"])])
    textos = []
    monkeypatch.setattr(lote_ui, "confirmar", lambda p, t, texto: textos.append((t, texto)) or False)
    w.envios.consultar()
    w.envios.marcar()
    assert [t for t, _ in textos] == ["Lote ENVÍOS", "Lote ROTURAS TOTALES"]
    assert "IRREVERSIBLE" in textos[1][1]
