"""Tests del flux subir_factura_ecooparts: classificació contra VO i garanties de
seguretat (mai puja res des d'una classificació). Sense xarxa ni credencials."""
from __future__ import annotations

import inspect
import sys
from pathlib import Path
from unittest.mock import patch

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))
import src.flujos.subir_factura_ecooparts as flujo
import src.crm.vo_client as vc


def _venta(codigo="EP9681460939", devolucion=None, **extra) -> dict:
    return {"codigo_pedido": codigo, "es_devolucion": devolucion or [],
            "factura_id": 282880, "numero": "VO-2626588", **extra}


def _clasif(ventas, codigo="EP9681460939"):
    with patch.object(flujo.vc, "buscar_ventas_por_pedido", return_value={}), \
         patch.object(flujo.vc, "lista_desde_respuesta", return_value=ventas):
        return flujo._clasificar_en_vo(object(), object(), codigo, "282772")


def test_clasificar_ok_treu_factura_i_nom_del_pdf():
    c = _clasif([_venta()])
    assert c.mode == "a_pujar"
    assert c.factura_id == "282880"
    assert c.nombre_pdf == "VO-2626588.pdf"
    assert c.idpedido == "282772"


def test_nom_del_pdf_no_duplica_extensio():
    c = _clasif([_venta(numero="VO-1.pdf")])
    assert c.nombre_pdf == "VO-1.pdf"


def test_clasificar_filtra_per_codigo_pedido_exacte():
    """El search de VO retorna coincidències parcials: s'ignoren."""
    ventas = [_venta(codigo="EP96814609399"), _venta(codigo="XEP9681460939"), _venta()]
    assert _clasif(ventas).mode == "a_pujar"


def test_clasificar_avisa_si_no_hi_ha_venda_exacta():
    c = _clasif([_venta(codigo="EP96814609399")])
    assert c.mode == "avisar" and "no trobada" in c.aviso


def test_clasificar_avisa_si_hi_ha_mes_duna_venda():
    c = _clasif([_venta(), _venta()])
    assert c.mode == "avisar" and "2 ventes" in c.aviso


def test_clasificar_avisa_si_venda_amb_devolucio():
    c = _clasif([_venta(devolucion=[{"id": 1}])])
    assert c.mode == "avisar" and "devolució" in c.aviso


def test_clasificar_avisa_si_la_venda_no_te_factura():
    venta = _venta()
    venta.pop("factura_id")
    c = _clasif([venta])
    assert c.mode == "avisar" and "no té factura" in c.aviso


def test_clasificar_error_del_crm_es_fallo():
    with patch.object(flujo.vc, "buscar_ventas_por_pedido", side_effect=RuntimeError("boom")):
        c = flujo._clasificar_en_vo(object(), object(), "EP1", "1")
    assert c.mode == "fallo" and "boom" in c.error


def test_credencials_vo_absents_no_s_amaguen():
    with patch.object(flujo.vc, "buscar_ventas_por_pedido",
                      side_effect=vc.SinCredencialesVOError("sense cred")):
        with pytest.raises(vc.SinCredencialesVOError):
            flujo._clasificar_en_vo(object(), object(), "EP1", "1")


# --- Factura ABANS de l'enviament (marcar_enviado._subir_factura_antes_envio) ---

import src.flujos.marcar_enviado as me
from src.flujos.subir_factura_ecooparts import _ClasifFactura


def _abans_envio(*, tiene=False, clasif=None, subir_excepcio=None, tiene_excepcio=None):
    clasif = clasif or _ClasifFactura(codigo="EP1", idpedido="9", factura_id="5",
                                      nombre_pdf="VO-1.pdf")
    subir = patch.object(flujo, "_subir", side_effect=subir_excepcio, return_value=1234)
    tiene_p = patch.object(me.ec, "tiene_factura", return_value=tiene,
                           side_effect=tiene_excepcio)
    with tiene_p, subir as s, \
         patch.object(flujo, "_clasificar_en_vo", return_value=clasif), \
         patch.object(me, "_audit_log") as audit:
        res = me._subir_factura_antes_envio(object(), object(), object(), object(), "EP1", "9")
    return res, s, audit


def test_la_factura_abans_de_l_enviament_esta_activa_i_es_pot_apagar():
    """Des del 28/10/2026 el flux diari puja la factura ABANS de l'enviament (en un
    Enviado, pujar-la l'esborra; per això mai després). Es pot apagar amb la constant."""
    assert me._FACTURA_ANTES_ENVIO_ACTIVA is True
    with patch.object(me, "_FACTURA_ANTES_ENVIO_ACTIVA", False), \
         patch.object(flujo, "_clasificar_en_vo") as clasif, \
         patch.object(flujo, "_subir") as subir:
        (msg, pujada) = me._subir_factura_antes_envio(object(), object(), object(), object(),
                                                       "EP1", "9")
    assert "DESACTIVADA" in msg and pujada is False
    clasif.assert_not_called()
    subir.assert_not_called()


# --- Procés pujar factura + restaurar l'enviament (Ecooparts simulat) -----------

class _EcoFals:
    """Ecooparts simulat amb el comportament REAL descobert el 27/10/2026: pujar la
    factura d'un Enviado el torna a Pagado i n'esborra transportista, seguiment i
    URL; tornar-lo a marcar Enviado ho recupera i la factura es conserva."""

    def __init__(self, *, reinicia=True, falla_marcar=0, falla_pujar=None):
        self.estat = {"idestado": "3", "trans": "DHL", "trk": "2541717220",
                      "url": "https://dhl/2541717220", "factura": False}
        self.reinicia, self.falla_marcar, self.falla_pujar = reinicia, falla_marcar, falla_pujar
        self.crides: list[str] = []

    def _reset(self):
        self.estat.update(idestado="2", trans="", trk="", url="")

    def obtener_piezas_vpe(self, sesion, cli, idpedido):
        e = self.estat
        return me.ec.VpeInfo(piezas={}, idestado=e["idestado"], transportista=e["trans"],
                             tracking=e["trk"], tracking_url=e["url"])

    def tiene_factura(self, sesion, cli, idpedido):
        return self.estat["factura"]

    def subir_factura(self, sesion, cli, idpedido, codigo, pdf, nom, dry_run=False):
        self.crides.append("subir")
        if self.falla_pujar == "abans":              # el servidor ni ho arriba a aplicar
            raise me.ec.EcoopartsError("HTTP 403 pujant")
        self.estat["factura"] = True
        if self.reinicia:
            self._reset()
        if self.falla_pujar == "despres":            # aplicat, però la verificació falla
            raise me.ec.EcoopartsError("la factura no es pot descarregar (HTTP 403)")
        return 1234

    def marcar_enviado(self, sesion, cli, idpedido, trans, trk, tracking_url="", dry_run=False):
        self.crides.append("marcar")
        if self.falla_marcar > 0:
            self.falla_marcar -= 1
            raise me.ec.EcoopartsError("HTTP 500")
        self.estat.update(idestado="3", trans=trans, trk=trk, url=tracking_url)


def _clasif_enviat() -> _ClasifFactura:
    return _ClasifFactura(codigo="EP1", idpedido="9", factura_id="5", nombre_pdf="VO-1.pdf",
                          transportista="DHL", tracking="2541717220",
                          tracking_url="https://dhl/2541717220")


def _executar(eco: _EcoFals):
    with patch.object(flujo, "ec", eco), patch.object(flujo, "_descargar_pdf_vo",
                                                     return_value=b"%PDF-1.7 x"), \
         patch.object(flujo, "_audit_log") as audit, patch.object(flujo.time, "sleep"):
        # `ec` fals: reaprofita les excepcions i constants del mòdul real
        eco.EcoopartsError, eco.ESTAT_ENVIADO = me.ec.EcoopartsError, me.ec.ESTAT_ENVIADO
        try:
            return flujo._pujar_i_restaurar(object(), object(), object(), object(),
                                            _clasif_enviat()), audit, None
        except Exception as e:  # noqa: BLE001
            return None, audit, e


def test_pujar_i_restaurar_cas_normal_deixa_enviado_amb_factura_i_enviament():
    eco = _EcoFals()
    octets, audit, err = _executar(eco)
    assert err is None and octets == 1234
    assert eco.estat == {"idestado": "3", "trans": "DHL", "trk": "2541717220",
                         "url": "https://dhl/2541717220", "factura": True}
    assert eco.crides == ["subir", "marcar"]          # factura primer, enviament després
    # Les dades d'enviament es desen a l'auditoria ABANS de tocar res.
    prev = audit.call_args_list[0].args[0]
    assert prev["accio"] == "factura_ecooparts_prev"
    assert (prev["transportista"], prev["tracking"]) == ("DHL", "2541717220")


def test_si_la_verificacio_de_la_pujada_falla_el_pedido_es_restaura_igualment():
    """Cas real del 27/10: la pujada s'havia aplicat (i havia reiniciat el pedido) però
    la descàrrega de verificació va donar 403. L'enviament s'ha de restaurar sempre."""
    eco = _EcoFals(falla_pujar="despres")
    octets, _, err = _executar(eco)
    assert isinstance(err, me.ec.EcoopartsError) and "no es pot descarregar" in str(err)
    assert eco.estat["idestado"] == "3" and eco.estat["trk"] == "2541717220"
    assert eco.estat["factura"] is True


def test_si_la_pujada_falla_abans_de_canviar_res_no_es_torna_a_marcar():
    eco = _EcoFals(falla_pujar="abans")
    _, _, err = _executar(eco)
    assert isinstance(err, me.ec.EcoopartsError)
    assert eco.crides == ["subir"]                    # cap marcar_enviado innecessari
    assert eco.estat["idestado"] == "3" and eco.estat["trk"] == "2541717220"


def test_marcar_enviado_amb_un_error_es_reintenta_una_vegada():
    eco = _EcoFals(falla_marcar=1)
    octets, _, err = _executar(eco)
    assert err is None and eco.crides == ["subir", "marcar", "marcar"]
    assert eco.estat["idestado"] == "3" and eco.estat["trk"] == "2541717220"


def test_si_no_es_pot_restaurar_llenca_postpujada_amb_les_dades_per_restaurar_a_ma():
    eco = _EcoFals(falla_marcar=99)
    _, _, err = _executar(eco)
    assert isinstance(err, flujo.PostPujadaError)
    missatge = str(err)
    assert "EP1" in missatge and "2541717220" in missatge and "DHL" in missatge
    assert "Pagado" in missatge


def test_la_classificacio_exigeix_enviado_amb_transportista_i_seguiment():
    """Sense transportista/seguiment a Ecooparts no es podria restaurar → no es puja."""
    def clasif(vpe_kwargs):
        vpe = me.ec.VpeInfo(piezas={}, **vpe_kwargs)
        ok = _ClasifFactura(codigo="EP1", idpedido="9", factura_id="5", nombre_pdf="VO-1.pdf")
        with patch.object(flujo, "_clasificar_en_vo", return_value=ok), \
             patch.object(flujo.ec, "obtener_piezas_vpe", return_value=vpe):
            return flujo._clasificar(object(), object(), object(), object(), "EP1", "9")

    bo = clasif(dict(idestado="3", transportista="DHL", tracking="123", tracking_url="u"))
    assert bo.mode == "a_pujar" and (bo.transportista, bo.tracking, bo.tracking_url) == ("DHL", "123", "u")
    assert "restaurar" in clasif(dict(idestado="3", transportista="", tracking="")).aviso
    assert "no és Enviado" in clasif(dict(idestado="2", transportista="DHL", tracking="1")).aviso


def test_abans_envio_puja_la_factura_i_ho_audita():
    (msg, pujada), subir, audit = _abans_envio()
    assert "VO-1.pdf pujada" in msg and pujada is True
    subir.assert_called_once()
    assert audit.call_args.args[0]["resultat"] == "OK"


def test_abans_envio_no_torna_a_pujar_si_ja_en_te():
    (msg, pujada), subir, _ = _abans_envio(tiene=True)
    assert "ja en tenia" in msg and pujada is False
    subir.assert_not_called()


def test_abans_envio_pedido_cancelat_o_amb_devolucio_no_puja_i_l_enviament_continua():
    """Cancel·lat/devolució a VO (la classificació ho avisa): no es puja factura."""
    c = _ClasifFactura(codigo="EP1", idpedido="9", aviso="venda amb devolució al CRM")
    (msg, pujada), subir, audit = _abans_envio(clasif=c)
    assert "NO pujada" in msg and "l'enviament continua" in msg and pujada is False
    subir.assert_not_called()
    assert audit.call_args.args[0]["resultat"] == "OMES"


def test_abans_envio_si_vo_no_te_factura_no_puja_i_l_enviament_continua():
    c = _ClasifFactura(codigo="EP1", idpedido="9", aviso="la venda del CRM no té factura")
    (msg, pujada), subir, _ = _abans_envio(clasif=c)
    assert "procesar-facturas-ecooparts" in msg and pujada is False
    subir.assert_not_called()


def test_abans_envio_un_error_no_es_propaga_i_no_impedeix_enviar():
    (msg, pujada), _, audit = _abans_envio(subir_excepcio=RuntimeError("boom"))
    assert "ERROR" in msg and "boom" in msg and "l'enviament continua" in msg
    assert pujada is False
    assert audit.call_args.args[0]["resultat"] == "ERROR"


def test_abans_envio_un_error_en_comprovar_no_es_propaga():
    (msg, pujada), subir, _ = _abans_envio(tiene_excepcio=RuntimeError("sessio caducada"))
    assert "ERROR" in msg and pujada is False
    subir.assert_not_called()


def test_la_factura_es_puja_abans_de_marcar_l_enviament_i_nomes_en_normals():
    """Ordre garantit al codi: factura PRIMER, ec.marcar_enviado(...) DESPRÉS; i només
    en enviaments normals (mai en cancel·lacions/rotura_total ni en rotura_parcial)."""
    one = inspect.getsource(me.cmd_marcar_enviado_ecooparts)
    i_normal = one.index("else:  # enviado_normal")
    i_factura = one.index("_subir_factura_antes_envio(")
    i_envio = one.index("ec.marcar_enviado(", i_factura)
    assert i_normal < i_factura < i_envio
    assert one.count("_subir_factura_antes_envio(") == 1

    # El lot (consola i app VOTools) executa cada enviament amb _ejecutar_envio_ec
    # (extret 03/11/2026): l'ordre factura → enviament es comprova allà.
    lot = inspect.getsource(me.cmd_procesar_pendientes_ecooparts)
    assert lot.count("_ejecutar_envio_ec(") == 1
    assert "_subir_factura_antes_envio(" not in lot
    un = inspect.getsource(me._ejecutar_envio_ec)
    i_factura = un.index("_subir_factura_antes_envio(")
    i_envio = un.index("ec.marcar_enviado(sesion_ec, cli_ec, c.pedido_ec.idpedido,\n"
                       "                           c.transportista", i_factura)
    assert i_factura < i_envio
    assert 'c.mode == "enviado_normal"' in un[i_factura - 300:i_factura]
    assert un.count("_subir_factura_antes_envio(") == 1


def _vpe(idestado: str, tracking: str):
    return me.ec.VpeInfo(piezas={}, idestado=idestado, transportista="DHL", tracking=tracking)


def _final(vpe=None, vpe_error=None, factura=True, tracking="123", pujada=True):
    with patch.object(me.ec, "obtener_piezas_vpe", return_value=vpe, side_effect=vpe_error), \
         patch.object(me.ec, "tiene_factura", return_value=factura):
        return me._comprovar_final(object(), object(), "9", tracking, pujada)


def test_comprovar_final_tot_correcte_no_dona_avis():
    assert _final(_vpe("3", "123")) == ""


def test_comprovar_final_avisa_si_el_pedido_no_ha_quedat_enviado():
    avis = _final(_vpe("2", ""))
    assert "REVISAR" in avis and "idestado='2'" in avis


def test_comprovar_final_avisa_si_el_seguiment_no_coincideix():
    assert "REVISAR" in _final(_vpe("3", "ALTRE"))


def test_comprovar_final_avisa_si_la_factura_no_consta():
    assert "factura no consta" in _final(_vpe("3", "123"), factura=False, pujada=True)


def test_comprovar_final_no_exigeix_factura_si_no_se_n_ha_pujat_cap():
    assert _final(_vpe("3", "123"), factura=False, pujada=False) == ""


def test_comprovar_final_no_llenca_si_falla_la_comprovacio():
    assert "no s'ha pogut comprovar" in _final(vpe_error=RuntimeError("xarxa"))


def test_la_classificacio_no_puja_res_a_ecooparts():
    """subir_factura (escriptura real) NOMÉS des del punt d'execució, darrere
    del "SI": ni la classificació ni el llistat la poden cridar."""
    assert "subir_factura" not in inspect.getsource(flujo._clasificar_en_vo)
    codi_lot = inspect.getsource(flujo.cmd_procesar_facturas_ecooparts)
    assert codi_lot.index('"SI"') < codi_lot.index("_pujar_i_restaurar(")
    codi_un = inspect.getsource(flujo.cmd_subir_factura_ecooparts)
    assert codi_un.index('"SI"') < codi_un.index("_pujar_i_restaurar(")
