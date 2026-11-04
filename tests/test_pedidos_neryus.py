"""Crear pedidos de Neryus (PRO → ERP → VO → PRO), sin red.

HTML y JSON recortados de las capturas reales del 04/11/2026 (pedidos 296187
y 296149) con los datos personales inventados.
"""

import pytest

import src.crm.vo_pedidos as vp
import src.flujos.pedidos_neryus as pn
import src.marketplaces.erp.client as erp
import src.marketplaces.pro.client as pro

LISTA_PRO = """
<section>
 <div id="pedido296187" class="row pedido">
  <div class="col-8">
   <a class="granmarcado" href="/id/T/pedido/296187/f/1">#<span id="pid296187">296187</span>
    <span title="ID plataforma #296187">Neryus</span></a>
   <a id="copy296187" class="marcador" href="/id/T/item/jgrecom810224/a/ver">810224</a>
   <strong>
     Filtro de carbono activo
   </strong>
   <span class="text-uppercase">JEEP GRAND CHEROKEE (WL) 4.0</span><br>
  </div>
  <div class="col-4"><span class="bot-2 las la-clock" title="pendiente"></span>
   <a class="bot-claro las la-check" href="/id/T/pedido/296187/e/v" title="verificado"></a></div>
 </div>
 <div id="pedido296150" class="row pedido">
  <div class="col-8">#<span id="pid296150">296150</span>
   <span title="ID plataforma #296150">UWP</span>
   <a id="copy296150">111</a><strong>Faro</strong><span class="text-uppercase">SEAT</span></div>
 </div>
</section>
"""

FICHA_PRO = """
<div id="pedido296187" class="row pedido">
 <a class="bot-claro las la-clock" href="#pedido296187" title="pendiente"></a>
 <span class="bot-si las la-check" title="verificado"></span>
 <span class="col granmarcado las la-check" title="verificado"> 04/Nov 12:02</span>
</div>
<table><tbody>
 <tr><td>Precio base</td><td></td><td class="mono">21,60</td></tr>
 <tr><td>Descuento 20%</td><td>-4,32</td><td class="mono">17,28</td></tr>
 <tr><td>IVA 21%</td><td>+3,63</td><td class="mono">20,91</td></tr>
 <tr><td><strong>TOTAL</strong></td><td></td><td><strong>20,91</strong></td></tr>
</tbody></table>
"""

FICHA_PENDIENTE = """
<div id="pedido296187" class="row pedido">
 <span class="bot-2 las la-clock" title="pendiente"></span>
 <a class="bot-claro las la-check" href="/e/v" title="verificado"></a>
 <span class="col granpendiente las la-check" title="verificado"> ----</span>
</div>
"""


# --- PRO ----------------------------------------------------------------------

def test_lista_pendiente_de_pro():
    filas = pro.parsear_pendientes_verificar(LISTA_PRO)
    assert [(f.pid, f.plataforma, f.jgrmp, f.pieza, f.vehiculo, f.es_neryus) for f in filas] == [
        ("296187", "Neryus", "810224", "Filtro de carbono activo",
         "JEEP GRAND CHEROKEE (WL) 4.0", True),
        ("296150", "UWP", "111", "Faro", "SEAT", False)]


def test_precio_neto_es_la_fila_descuento():
    assert pro.precios_pedido(FICHA_PRO) == (17.28, 20.91)
    assert pro.precios_pedido("<table><tbody><tr><td>TOTAL</td><td></td><td>9</td></tr>"
                              "</tbody></table>") == (None, 9.0)


def test_verificado_segun_la_ficha_real():
    assert pro.esta_verificado(FICHA_PRO, "296187")
    assert not pro.esta_verificado(FICHA_PENDIENTE, "296187")
    assert not pro.esta_verificado(FICHA_PRO, "999")


def test_verificar_envia_el_formulario_real():
    import httpx
    vistas = []

    def manejador(req):
        vistas.append(req)
        return httpx.Response(200, text="ok")

    with httpx.Client(transport=httpx.MockTransport(manejador)) as cli:
        pro.verificar_pedido("TOK", cli, "296187", pro.MOTIVO_NO_DISPONIBLE)
    req = vistas[0]
    assert req.method == "POST"
    assert req.url.path == "/id/TOK/pedido/296187/a/verificarguardar"
    assert req.content == b"motivo=1&otro="


# --- VO -----------------------------------------------------------------------

LISTAS_VO = {
    "marcas": [{"id": 81, "nombre": "Jeep"}, {"id": 126, "nombre": "Peugeot"}],
    "modelos": [{"id": 923, "nombre": "Cherokee", "marca_id": 81},
                {"id": 926, "nombre": "Grand Cherokee", "marca_id": 81},
                {"id": 1461, "nombre": "207", "marca_id": 126}],
    "tipo_piezas": [{"id": 36, "nombre": "LUZ CENTRAL DE FRENO", "peso": 2, "largo": 32,
                     "ancho": 21, "alto": 13, "familia_tipo_pieza_id": 2}],
    "recambistas": [{"id": 5, "username": "adonis", "active": True},
                    {"id": 59, "username": "marc", "active": True}],
    "finanzas": [{"id": 59, "username": "marc", "active": True}],
}

PIEZA_INTEGRACION = {
    "id": 3102008341, "id_original": "640023", "precio_original": 3.18, "referencia": "6350Y2",
    "tipo_pieza_id": 36, "precio_compra": 3.18, "tipo_garantia_id": 4, "precio_venta": "9.60",
    "nombre": "luz central de freno", "marca": "PEUGEOT", "modelo": "207 CC",
    "proveedor_id": 409,
    "proveedor": {"id": 409, "codigo_postal": "25600", "poblacion": "Balaguer",
                  "area": "Lleida, Cataluña", "pais_id": 1, "pais": {"id": 1, "codigo": "ES"}},
}

# Orden de claves del cuerpo real de POST /piezas/ (296149).
CLAVES_PIEZA_REAL = [
    "modelo_id", "marca_id", "tipo_garantia_id", "tipo_pieza_id", "precio_transporte",
    "precio_venta", "precio_compra", "precio_original", "referencia_pieza", "nombre",
    "id_referencia_plataforma", "url", "casco", "observaciones", "proveedor", "con_descuento",
    "disponible", "integracion", "pieza_integracion_id", "unidades", "integracion_json",
    "familia_tipo_pieza_id", "descuento", "tarifa_valor", "tarifa_tipo", "id", "integraciones",
    "proveedor_id", "km_motor", "servicio_envio", "peso", "medidas"]


def test_cuerpo_pieza_como_la_captura_real():
    c = vp.cuerpo_pieza(PIEZA_INTEGRACION, 9.22, LISTAS_VO)
    assert list(c) == CLAVES_PIEZA_REAL
    assert (c["marca_id"], c["modelo_id"], c["precio_venta"], c["nombre"], c["medidas"],
            c["peso"]) == (126, 1461, 9.22, "luz central de freno PEUGEOT 207 CC", "32x21x13", 2)
    envio = c["servicio_envio"]
    assert (envio["transportista_id"], envio["servicio_envio_id"], envio["precio_transporte"],
            envio["pais_origen_id"], envio["pais_destino_id"]) == (1, 1, 0, 1, 7)
    assert envio["origen"] == {"codigo_postal": "25600", "poblacion": "Balaguer",
                               "provincia": "Lleida", "area": "Cataluña", "pais_id": 1,
                               "pais": "ES"}
    assert envio["destino"]["poblacion"] == "Ferrara"


def test_modelo_mas_exacto_que_la_web():
    mm = vp.elegir_marca_modelo(LISTAS_VO, "JEEP", "GRAND CHEROKEE (WL)")
    assert (mm.marca_id, mm.modelo_id) == (81, 926)  # la web cogió 923 «Cherokee»
    assert vp.elegir_marca_modelo(LISTAS_VO, "OPEL", "CORSA").marca_id is None


def test_formdata_presupuesto_como_la_web():
    pieza = {"id": 99666, "precio_venta": 9.22, "precio_tarifa": None, "integracion": True,
             "con_descuento": False, "peso": 2.0, "fotos": None, "integracion_ventas": [],
             "proveedor": {"id": 409, "pais": {"codigo": "ES"}},
             "servicio_envio": {"id": 99483, "recogida_id": ""}}
    campos = vp.campos_presupuesto(pieza, total=9.22, created_by=59)
    assert campos[:9] == [
        ("bastidor", "No facilita"), ("validado", "true"), ("total", "9.22"),
        ("total_envio", "0.00"), ("iva", "21"), ("total_iva", "11.16"),
        ("entity_id", "31798"), ("created_by", "59"), ("direccion_envio_id", "36529")]
    assert campos[9:] == [
        ("piezas[0][id]", "99666"), ("piezas[0][precio_venta]", "9.22"),
        ("piezas[0][integracion]", "true"), ("piezas[0][con_descuento]", "false"),
        ("piezas[0][peso]", "2"), ("piezas[0][proveedor][id]", "409"),
        ("piezas[0][proveedor][pais][codigo]", "ES"),
        ("piezas[0][servicio_envio][id]", "99483"),
        ("piezas[0][servicio_envio][recogida_id]", ""),
        ("piezas[0][unidades]", "1")]


def test_total_con_iva_redondea_como_vo():
    assert vp.total_con_iva(17.28) == 20.91
    assert vp.total_con_iva(9.22) == 11.16  # PRO dice 11,15: diferencia aceptada


def test_usuario_por_nombre_de_pila():
    assert vp.candidatos_usuario(LISTAS_VO, "Marc") == [{"id": 59, "username": "marc"}]
    assert vp.candidatos_usuario(LISTAS_VO, "Adonis") == [{"id": 5, "username": "adonis"}]
    assert vp.candidatos_usuario(LISTAS_VO, "Pepe") == []
    import base64
    import json
    cuerpo = base64.urlsafe_b64encode(json.dumps({"given_name": "Marc"}).encode()).decode()
    assert vp.nombre_de_pila(f"x.{cuerpo.rstrip('=')}.y") == "Marc"


# --- Flujo --------------------------------------------------------------------

def _pieza_erp(id_, estado, ref="6350Y2"):
    return erp.PiezaErp(1, id_, estado, ref)


@pytest.fixture
def mundo(monkeypatch):
    """PRO/ERP/VO falsos. ``m`` se ajusta en cada prueba."""
    m = {"neto": 9.22, "venta": None, "erp": {"640023": _pieza_erp("640023", 4)},
         "alternativas": [], "stock": {"640023": PIEZA_INTEGRACION}, "escrituras": []}
    monkeypatch.setattr(pro, "obtener_pagina_pedido",
                        lambda t, c, pid: "VERIFICADO" if m.get("verificado") else "FICHA")
    monkeypatch.setattr(pro, "precios_pedido", lambda html: (m["neto"], 11.15))
    monkeypatch.setattr(pro, "esta_verificado", lambda html, pid: html == "VERIFICADO")
    monkeypatch.setattr(vp, "venta_del_pedido", lambda s, c, pid: m["venta"])
    monkeypatch.setattr(erp, "buscar_por_id", lambda s, c, i: m["erp"].get(i))
    monkeypatch.setattr(erp, "alternativas_almacenadas",
                        lambda s, c, ref, excluir="": m["alternativas"])
    monkeypatch.setattr(vp, "stock_integracion", lambda s, c, i: m["stock"].get(i))

    def escritura(nombre, resultado=None):
        def f(*a, **k):
            m["escrituras"].append(nombre)
            if isinstance(resultado, Exception):
                raise resultado
            return resultado
        return f

    m["escritura"] = escritura
    monkeypatch.setattr(vp, "crear_pieza",
                        escritura("pieza", {"id": 99666, "servicio_envio": {"id": 1}}))
    monkeypatch.setattr(vp, "crear_presupuesto",
                        escritura("presupuesto", {"id": 90043, "numero": "PVO-2637621"}))

    def venta(*a, **k):
        m["escrituras"].append("venta")
        m["venta"] = {"numero": "VO-2631084", "codigo_pedido": "296149"}

    monkeypatch.setattr(vp, "crear_venta", venta)

    def verificar(t, c, pid, motivo, otro=""):
        m["escrituras"].append(f"pro motivo={motivo}")
        m["verificado"] = motivo == pro.MOTIVO_DISPONIBLE

    monkeypatch.setattr(pro, "verificar_pedido", verificar)
    monkeypatch.setattr(pn, "_audit_log", lambda e: None)
    return m


FILA = pro.PedidoProNuevo("296149", "Neryus", "640023", "Luz central de freno", "PEUGEOT 207 CC")


def _clasificar():
    return pn.clasificar(None, None, "TOK", None, FILA)


def test_clasificar_almacenada_lista_y_no_escribe(mundo):
    p = _clasificar()
    assert (p.modo, p.id_usar, p.precio_neto, p.estado_erp) == ("crear", "640023", 9.22,
                                                                 "Almacenada")
    assert mundo["escrituras"] == []


def test_clasificar_reservada_con_alternativa(mundo):
    mundo["erp"]["640023"] = _pieza_erp("640023", 5)
    mundo["alternativas"] = [_pieza_erp("700001", 4)]
    mundo["stock"]["700001"] = {**PIEZA_INTEGRACION, "id_original": "700001"}
    p = _clasificar()
    assert (p.modo, p.id_usar, p.estado_erp) == ("alternativa", "700001", "Reservada")


def test_clasificar_sin_alternativa_no_disponible(mundo):
    mundo["erp"]["640023"] = _pieza_erp("640023", 6)
    p = _clasificar()
    assert p.modo == "no_disponible" and "Vendida" in p.aviso


@pytest.mark.parametrize("cambio, modo", [
    ({"venta": {"numero": "VO-1", "codigo_pedido": "296149"}}, "ya_existe"),
    ({"neto": None}, "revisar"),
    ({"erp": {}}, "revisar"),
    ({"stock": {}}, "revisar"),
])
def test_clasificar_casos_a_revisar(mundo, cambio, modo):
    mundo.update(cambio)
    assert _clasificar().modo == modo
    assert mundo["escrituras"] == []


def test_crear_venta_en_orden_y_verifica(mundo):
    r = pn.crear_venta(None, None, "TOK", None, _clasificar(), listas=LISTAS_VO, created_by=59)
    assert mundo["escrituras"] == ["pieza", "presupuesto", "venta", "pro motivo=0"]
    assert (r.ok, r.verificado, r.presupuesto, r.venta) == (True, True, "PVO-2637621",
                                                            "VO-2631084")


def test_crear_venta_no_duplica_si_ya_hay_venta(mundo):
    plan = _clasificar()
    mundo["venta"] = {"numero": "VO-9", "codigo_pedido": "296149"}
    r = pn.crear_venta(None, None, "TOK", None, plan, listas=LISTAS_VO, created_by=59)
    assert not r.ok and "VO-9" in r.detalle
    assert mundo["escrituras"] == []


def test_crear_venta_si_la_pieza_ya_no_esta_almacenada(mundo):
    plan = _clasificar()
    mundo["erp"]["640023"] = _pieza_erp("640023", 5)
    r = pn.crear_venta(None, None, "TOK", None, plan, listas=LISTAS_VO, created_by=59)
    assert not r.ok and "Reservada" in r.detalle and mundo["escrituras"] == []


def test_fallo_a_medias_dice_lo_que_ya_se_creo(mundo, monkeypatch):
    monkeypatch.setattr(vp, "crear_presupuesto",
                        mundo["escritura"]("presupuesto", vp.VOPedidoError("HTTP 500")))
    r = pn.crear_venta(None, None, "TOK", None, _clasificar(), listas=LISTAS_VO, created_by=59)
    assert not r.ok
    assert "Crear presupuesto" in r.detalle and "pieza 99666" in r.detalle
    assert mundo["escrituras"] == ["pieza", "presupuesto"]  # no sigue a la venta


def test_no_disponible_marca_motivo_1(mundo):
    r = pn.marcar_no_disponible("TOK", None, pn.PlanNeryus("296149", "640023",
                                                           modo="no_disponible"))
    assert r.ok and mundo["escrituras"] == ["pro motivo=1"]


# --- Servicio y pantalla ------------------------------------------------------

def test_procesar_exige_confirmacion_y_simula_sin_red():
    from vo_tools.lote import ESTADO_SIMULADO, ConfirmacionRequeridaError
    from vo_tools.neryus_uwp import pedidos_service as s
    planes = [pn.PlanNeryus("1", "640023", modo="crear", precio_neto=9.22, id_usar="640023"),
              pn.PlanNeryus("2", "1", modo="no_disponible"),
              pn.PlanNeryus("3", "2", modo="ya_existe")]
    with pytest.raises(ConfirmacionRequeridaError):
        s.procesar_pedidos(planes)
    r = s.procesar_pedidos(planes, dry_run=True)
    assert [(x.clave, x.estado) for x in r] == [("1", ESTADO_SIMULADO), ("2", ESTADO_SIMULADO)]
    assert "11.16" in r[0].detalle


def test_sin_usuario_de_vo_no_crea_ventas(monkeypatch):
    from vo_tools.neryus_uwp import pedidos_service as s
    monkeypatch.setattr(s, "usuario_vo", s.EstadoUsuario(None, []))
    with pytest.raises(s.UsuarioVOError):
        s.procesar_pedidos([pn.PlanNeryus("1", "x", modo="crear", precio_neto=1.0)],
                           confirmado=True)


def test_pantalla_crear_pedidos(qapp, monkeypatch):
    from vo_tools.neryus_uwp import pedidos_service as s
    from vo_tools.neryus_uwp.pedidos_widget import CrearPedidosNeryusWidget
    from vo_tools.neryus_uwp.widget import NeryusWidget
    monkeypatch.setattr(s, "usuario_vo", s.EstadoUsuario({"id": 59, "username": "marc"},
                                                         [{"id": 59, "username": "marc"}]))
    w = CrearPedidosNeryusWidget()
    planes = [pn.PlanNeryus("1", "640023", "Luz", modo="crear", precio_neto=9.22,
                            id_usar="640023"),
              pn.PlanNeryus("2", "810224", "Filtro", modo="alternativa", precio_neto=17.28,
                            id_usar="700001"),
              pn.PlanNeryus("3", "5", "Faro", modo="no_disponible", estado_erp="Vendida")]
    w._al_clasificar(planes)
    assert w.etiqueta_usuario.text() == "Las ventas se crearán como: marc"
    lotes = dict(w.lotes(w.pendientes_de_procesar()))
    assert [p.pid for p in lotes["CREAR VENTAS"]] == ["1", "2"]
    assert [p.pid for p in lotes["NO DISPONIBLE EN PRO"]] == ["3"]
    assert w.tabla.valor(0, 4) == "9,22 €"
    assert w.tabla.valor(1, 3) == "700001"  # se enseña la alternativa
    assert "marc" in w.aviso_confirmacion("CREAR VENTAS")
    tabs = NeryusWidget()
    assert [tabs.pestanas.tabText(i) for i in range(tabs.pestanas.count())] == [
        "Crear pedidos", "Marcar enviados"]
