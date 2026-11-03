"""Tests de la correcció de ventes RecambioFacil (DIF_IMPORTE).

Dades sintètiques amb l'estructura REAL capturada al CRM (20/10/2026). Cap test
crida el CRM.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))
import src.flujos.corregir_ventas_rf as cv
import src.flujos.ventas_rf as vr


def _venta(id=100, total=64.45, total_iva=77.98, **kw):
    v = {"id": id, "numero": f"VO-{id}", "total": str(total), "subtotal": str(total),
         "total_iva": str(total_iva), "total_envio": "0.00", "total_casco": "0.00",
         "total_descuento": "0.00", "codigo_pedido": "4854276", "plataforma_id": 3,
         "presupuesto_id": 81053, "direccion_envio_id": 22693, "es_devolucion": [],
         "piezas": [{"id": 89579, "id_referencia_plataforma": "787055",
                     "referencia_pieza": "9826878080", "precio_venta": total,
                     "venta_relationship": {"unidades": 1}}]}
    v.update(kw)
    return v


def _p(total=56.40, pago=68.24, **kw):
    p = {"codigo": "4854276", "total": total, "pago": pago, "anulado": False,
         "devolucion": False, "fecha": "2026-08-25 13:00:00", "vat": ""}
    p.update(kw)
    return p


# --- ventas_rf ---------------------------------------------------------------

def test_num_decimal_coma():
    assert vr.num("59,85") == 59.85
    assert vr.num("1.234,50") == 1234.5
    assert vr.num("") is None


def test_tolerancia_un_centim():
    assert vr.igual(24.20, 24.21)
    assert not vr.igual(24.20, 24.22)


def test_evaluar_ok_y_dif():
    assert vr.evaluar(_p(64.45, 77.98), [_venta()])["estado"] == "OK"
    assert vr.evaluar(_p(), [_venta()])["estado"] == "DIF_IMPORTE"


def test_evaluar_iva_distinto_pero_importe_con_iva_correcto_es_ok():
    # 4767171: client PT sense VIES vàlid -> IVA 23%; RF paga 9,69 (8,01 x 1,21)
    v = _venta(total=7.88, total_iva=9.69)
    ev = vr.evaluar(_p(8.01, 9.69), [v])
    assert ev["estado"] == "OK"
    assert "IVA del client diferent" in ev["detalle"]
    # si l'import amb IVA tampoc quadra, segueix sent DIF_IMPORTE
    assert vr.evaluar(_p(8.01, 9.85), [v])["estado"] == "DIF_IMPORTE"


def test_evaluar_no_en_crm():
    assert vr.evaluar(_p(), [])["estado"] == "NO_EN_CRM"


def test_evaluar_sin_rectificativa_y_vigente_es_la_ultima():
    vieja = _venta(id=100, total=64.45, total_iva=77.98)
    nueva = _venta(id=200, total=56.40, total_iva=68.24)
    ev = vr.evaluar(_p(), [vieja, nueva])
    assert ev["estado"] == "SIN_RECTIFICATIVA"
    vieja["es_devolucion"] = [{"id": 1}]
    assert vr.evaluar(_p(), [vieja, nueva])["estado"] == "OK"


def test_evaluar_iva_0_posible():
    ev = vr.evaluar(_p(12.11, 12.11), [_venta(total=12.11, total_iva=14.65)])
    assert "IVA_0_POSIBLE" in ev["estado"]


def test_evaluar_falta_rectificativa_anulada():
    ev = vr.evaluar(_p(64.45, 77.98, anulado=True), [_venta()])
    assert ev["estado"] == "FALTA_RECT_ANULADA"


# --- construir_plan ------------------------------------------------------------

def test_plan_basico():
    plan = cv.construir_plan(_p(), [_venta()])
    assert plan["presupuesto_id"] == 81053
    assert plan["direccion_envio_id"] == 22693
    assert plan["precio_nuevo"] == 56.40
    assert plan["precio_actual"] == 64.45
    assert plan["id_ref"] == "787055"


def test_plan_ok_no_actua():
    with pytest.raises(cv.CorreccionNoAplicable, match="ja és correcta"):
        cv.construir_plan(_p(64.45, 77.98), [_venta()])


def test_plan_rechaza_otros_avisos():
    with pytest.raises(cv.CorreccionNoAplicable, match="només es corregeix DIF_IMPORTE"):
        cv.construir_plan(_p(anulado=True), [_venta()])


def test_plan_rechaza_multipieza_y_unidades_y_envio():
    v = _venta()
    v["piezas"] = v["piezas"] * 2  # mateix id_referencia_plataforma dues vegades
    with pytest.raises(cv.CorreccionNoAplicable, match="repetit"):
        cv.construir_plan(_p(), [v])
    v = _venta()
    v["piezas"][0]["venta_relationship"]["unidades"] = 2
    with pytest.raises(cv.CorreccionNoAplicable, match="unitats"):
        cv.construir_plan(_p(), [v])
    with pytest.raises(cv.CorreccionNoAplicable, match="total_envio"):
        cv.construir_plan(_p(), [_venta(total_envio="7.60")])


def test_plan_rechaza_sin_direccion():
    with pytest.raises(cv.CorreccionNoAplicable, match="direccion_envio_id"):
        cv.construir_plan(_p(), [_venta(direccion_envio_id=None)])


# --- cossos --------------------------------------------------------------------

def test_cuerpo_devolucion_como_captura_real():
    v = _venta()
    c = cv.cuerpo_devolucion(v, v["piezas"])
    assert c == {
        "concepto": "", "total": 64.45, "total_envio": 0, "total_casco": 0,
        "total_envio_devolucion": 0, "venta_id": 100, "tipo_devolucion_id": 2,
        "piezas": [{"pieza_id": 89579, "envio": True, "cancelar_envio": False,
                    "importe": 64.45, "importe_envio": "0.00", "unidades": 1,
                    "casco": False, "importe_casco": 0, "envio_devolucion": False,
                    "importe_envio_devolucion": "0"}]}


def test_cuerpo_pieza_cambia_solo_precio_y_anade_campos_ui():
    pieza = {"id": 96781, "precio_venta": 52.8, "precio_original": 52.8,
             "presupuesto_relationship": {"unidades": 1},
             "proveedor": {"id": 409}, "tipo_pieza": {"familia_tipo_pieza_id": 11}}
    c = cv.cuerpo_pieza(pieza, 87464, 46.2)
    assert c["precio_venta"] == 46.2 and c["precio_original"] == 52.8
    assert (c["unidades"], c["proveedor_id"], c["presupuesto_id"],
            c["familia_tipo_pieza_id"], c["integraciones"]) == (1, 409, 87464, 11, "")
    assert pieza["precio_venta"] == 52.8  # no muta l'original


def test_cuadra():
    assert cv._cuadra({"total": 46.2, "total_iva": 55.9}, _p(46.2, 55.9))
    assert not cv._cuadra({"total": 46.2, "total_iva": 55.0}, _p(46.2, 55.9))
    assert cv._cuadra({"total": 46.2, "total_iva": 1}, _p(46.2, 0))  # sense pago


# --- CSV -----------------------------------------------------------------------

def test_leer_csv_agrupa_lineas(tmp_path):
    f = tmp_path / "p.csv"
    f.write_bytes(
        ('"Código pedido";Fecha;"Total (sin IVA)";"Pedido anulado";"Importe RF pago";'
         '"Cod. Devolucion";VAT\n'
         '4900740;"2026-09-11 17:12:06";263,55;NO;318,90;;B1\n'
         '4900740;"2026-09-11 17:12:06";263,55;NO;318,90;;B1\n'
         '4900741;"2026-09-11 17:12:06";10,00;SI;12,10;5;B2\n').encode("cp1252"))
    r = vr.leer_csv(f)
    assert len(r) == 2
    assert r["4900740"]["total"] == 263.55 and r["4900740"]["pago"] == 318.90
    assert r["4900741"]["anulado"] and r["4900741"]["devolucion"]


# --- Multipeça (captura real 4890048: venta 71268) ---------------------------------

def _venta_2p():
    v = _venta(id=71268, total=52.69, total_iva=63.75, codigo_pedido="4890048")
    v["piezas"] = [
        {"id": 91202, "id_referencia_plataforma": "987368", "referencia_pieza": "9806313580",
         "precio_venta": 25.92, "venta_relationship": {"unidades": 1}},
        {"id": 91204, "id_referencia_plataforma": "772901", "referencia_pieza": "9816746580",
         "precio_venta": 26.77, "venta_relationship": {"unidades": 1}}]
    return v


def _p_2p(**kw):
    p = _p(46.11, 55.79, codigo="4890048")
    p["lineas"] = {"987368": 22.68, "772901": 23.43}
    p.update(kw)
    return p


def test_plan_multipieza_precio_por_peza_del_csv():
    plan = cv.construir_plan(_p_2p(), [_venta_2p()])
    assert [(x["id_ref"], x["precio_actual"], x["precio_nuevo"]) for x in plan["piezas"]] == [
        ("987368", 25.92, 22.68), ("772901", 26.77, 23.43)]
    assert plan["precio_nuevo"] == 46.11 and plan["precio_actual"] == 52.69


def test_plan_multipieza_rechaza_si_no_coincide_o_no_quadra():
    with pytest.raises(cv.CorreccionNoAplicable, match="no coincideixen"):
        cv.construir_plan(_p_2p(lineas={"987368": 22.68}), [_venta_2p()])
    with pytest.raises(cv.CorreccionNoAplicable, match="no coincideixen"):
        cv.construir_plan(_p_2p(lineas_conflicto=True), [_venta_2p()])
    with pytest.raises(cv.CorreccionNoAplicable, match="no quadra"):
        cv.construir_plan(_p_2p(lineas={"987368": 22.68, "772901": 30.00}), [_venta_2p()])


def test_cuerpo_devolucion_dos_piezas_como_captura_real():
    v = _venta_2p()
    c = cv.cuerpo_devolucion(v, v["piezas"])
    assert c["total"] == 52.69 and c["venta_id"] == 71268 and c["tipo_devolucion_id"] == 2
    assert [(x["pieza_id"], x["importe"], x["cancelar_envio"]) for x in c["piezas"]] == [
        (91202, 25.92, False), (91204, 26.77, False)]


def test_leer_csv_lineas_por_id_de_denominacion(tmp_path):
    f = tmp_path / "p.csv"
    f.write_bytes(
        ('"Código pedido";Fecha;"Denominación";"Precio unidad";"Total (sin IVA)";'
         '"Pedido anulado";"Importe RF pago";"Cod. Devolucion";VAT\n'
         '4890048;"2026-09-08 10:00:00";"987368 - ELECTROVENTILADOR";22,68;46,11;NO;55,79;;B1\n'
         '4890048;"2026-09-08 10:00:00";"772901 - CONDENSADOR";23,43;46,11;NO;55,79;;B1\n').encode("cp1252"))
    p = vr.leer_csv(f)["4890048"]
    assert p["lineas"] == {"987368": 22.68, "772901": 23.43}
    assert not p["lineas_conflicto"] and p["total"] == 46.11


# --- Almacén ---------------------------------------------------------------------

def _row(id=69886, origin_id=75835, codigo="4777366", estado_id=1):
    return {"id": id, "origin_id": origin_id, "codigo_pedido": codigo,
            "estado": {"id": estado_id, "nombre": "X"}}


def test_elegir_pedido_almacen_solo_la_venta_nueva_pendiente():
    rows = [_row(id=1, origin_id=67322),            # venda antiga
            _row(id=2, origin_id=75835, estado_id=2),  # ja descarregat
            _row(id=3, origin_id=75835),             # la bona
            _row(id=4, origin_id=75835, codigo="999")]
    assert cv.elegir_pedido_almacen(rows, "4777366", 75835)["id"] == 3
    assert cv.elegir_pedido_almacen(rows[:2], "4777366", 75835) is None


# --- VIES -------------------------------------------------------------------------

def test_separar_vat():
    import src.lib.vies as vies
    assert vies.separar_vat("PT212676202") == ("PT", "212676202")
    assert vies.separar_vat("pt 212.676-202") == ("PT", "212676202")
    assert vies.separar_vat("212676202", "PT") == ("PT", "212676202")
    assert vies.separar_vat("123456789", "GR") == ("EL", "123456789")
    with pytest.raises(vies.ViesError):
        vies.separar_vat("")
    with pytest.raises(vies.ViesError):
        vies.separar_vat("212676202")


def test_validar_solo_si_isvalid_true(monkeypatch):
    import src.lib.vies as vies
    monkeypatch.setattr(vies, "consultar", lambda p, n: {"isValid": True, "userError": "VALID"})
    assert vies.validar("PT212676202")[0] is True
    monkeypatch.setattr(vies, "consultar", lambda p, n: {"isValid": False, "userError": "INVALID"})
    assert vies.validar("PT212676202")[0] is False
    monkeypatch.setattr(vies, "consultar", lambda p, n: {"userError": "MS_UNAVAILABLE"})
    assert vies.validar("PT212676202")[0] is False


def _pres_iva0():
    return {"id": 2, "iva": 0, "total": 10.59, "total_iva": 10.59,
            "cliente": {"cif": "PT212676202", "pais_facturacion": {"codigo": "PT"}},
            "piezas": [{"id": 9, "precio_venta": 10.59}]}


def _fake_ejecutar(monkeypatch, tmp_path, vies_result):
    """Cablatge falç del CRM/Almacén; retorna la llista de crides d'escriptura."""
    import src.lib.vies as vies
    calls: list[str] = []
    fila = {"codigo_pedido": "4854276", "plataforma_id": 3}
    busquedas = iter([[{"id": 1, **fila}], [{"id": 1, **fila}, {"id": 2, "numero": "PVO-2", **fila}]])
    monkeypatch.setattr(cv.rf, "buscar_presupuestos", lambda s, c, ref: next(busquedas))
    monkeypatch.setattr(cv.rf, "duplicar_presupuesto", lambda s, c, i: calls.append("duplicar"))
    monkeypatch.setattr(cv.rf, "asignar_direccion", lambda s, c, i, d: _pres_iva0())
    monkeypatch.setattr(cv.rf, "crear_venta", lambda s, c, i, cod: calls.append("venta"))
    monkeypatch.setattr(cv.rf, "crear_devolucion", lambda s, c, b: calls.append("devolucion") or {"id": 1})
    monkeypatch.setattr(vies, "validar", lambda cif, pais="": vies_result)
    monkeypatch.setattr(cv, "_audit_log", lambda e: None)
    monkeypatch.setattr(cv, "_pendientes_vies_path", lambda: tmp_path / "pend.csv")
    return calls


def test_ejecutar_vies_no_valido_no_genera_venta_ni_rectifica(monkeypatch, tmp_path):
    calls = _fake_ejecutar(monkeypatch, tmp_path, (False, "VIES PT212676202: isValid=False"))
    plan = cv.construir_plan(_p(10.59, 10.59), [_venta(total=12.11, total_iva=12.11)])
    with pytest.raises(cv.ViesNoValidoError, match="NO es genera la venda"):
        cv.ejecutar(object(), object(), plan)
    assert calls == ["duplicar"]  # ni venta ni rectificativa
    linea = (tmp_path / "pend.csv").read_text(encoding="utf-8-sig")
    assert "4854276" in linea and "isValid=False" in linea


def test_ejecutar_vies_tambien_se_comprueba_con_iva_21(monkeypatch, tmp_path):
    calls = _fake_ejecutar(monkeypatch, tmp_path, (False, "VIES ESB14693865: isValid=False"))
    pres21 = {**_pres_iva0(), "iva": 21, "total": 56.40, "total_iva": 68.24,
              "cliente": {"cif": "ESB14693865", "pais_facturacion": {"codigo": "ES"}}}
    monkeypatch.setattr(cv.rf, "asignar_direccion", lambda s, c, i, d: pres21)
    plan = cv.construir_plan(_p(), [_venta()])
    with pytest.raises(cv.ViesNoValidoError):
        cv.ejecutar(object(), object(), plan)
    assert calls == ["duplicar"]  # ni venta ni rectificativa


def test_ejecutar_vies_valido_continua_hasta_generar_venta(monkeypatch, tmp_path):
    calls = _fake_ejecutar(monkeypatch, tmp_path, (True, "VIES PT212676202: isValid=True"))
    # talla just després de crear_venta: evaluem amb una venda ja corregida i
    # Almacén fals, per no dependre de res extern
    nueva = _venta(id=200, total=10.59, total_iva=10.59)
    vieja = _venta(id=100, total=12.11, total_iva=12.11)
    monkeypatch.setattr(cv, "ventas_rf_de_pedido", lambda s, c, cod: [vieja, nueva])
    monkeypatch.setattr(cv, "_gestionar_almacen", lambda s, c, plan, vid: calls.append("almacen"))

    def devolucion(s, c, b):
        calls.append("devolucion")
        vieja["es_devolucion"] = [{"id": 1}]
        return {"id": 1}
    monkeypatch.setattr(cv.rf, "crear_devolucion", devolucion)
    plan = cv.construir_plan(_p(10.59, 10.59), [_venta(total=12.11, total_iva=12.11)])
    cv.ejecutar(object(), object(), plan)
    assert calls == ["duplicar", "venta", "devolucion", "almacen"]


# --- Lot --------------------------------------------------------------------------

def _preparar_lote(monkeypatch, codigos, resultado, respuesta="SI"):
    pedidos = {c: _p(codigo=c) for c in codigos}
    monkeypatch.setattr(cv, "leer_csv", lambda path: pedidos)
    monkeypatch.setattr(cv, "ventas_rf_de_pedido", lambda s, c, cod: [_venta()])
    monkeypatch.setattr(cv, "_audit_log", lambda e: None)
    monkeypatch.setattr("builtins.input", lambda prompt="": respuesta)
    ejecutadas: list[str] = []

    def ejecutar(s, c, plan, **kw):
        cod = plan["p"]["codigo"]
        ejecutadas.append(cod)
        r = resultado[cod]
        if isinstance(r, BaseException):
            raise r
    monkeypatch.setattr(cv, "ejecutar", ejecutar)
    return ejecutadas


def test_lote_continua_tras_vies_y_error_y_resume(monkeypatch, capsys):
    ejec = _preparar_lote(monkeypatch, ["1", "2", "3", "4"], {
        "1": None, "2": cv.ViesNoValidoError("VIES no valid"),
        "3": cv.CorreccionError("peta"), "4": None})
    rc = cv.cmd_corregir_ventas_rf_lote("x.csv", None, None)
    out = capsys.readouterr().out
    assert ejec == ["1", "2", "3", "4"]          # no s'atura a la 2 ni a la 3
    assert rc == 1                                # hi ha un error
    assert "Corregides              :    2" in out
    assert "Sense generar (VIES)    :    1" in out
    assert "Errors                  :    1" in out


def test_lote_cancelado_no_ejecuta_nada(monkeypatch):
    ejec = _preparar_lote(monkeypatch, ["1", "2"], {"1": None, "2": None}, respuesta="no")
    assert cv.cmd_corregir_ventas_rf_lote("x.csv", None, None) == 1
    assert ejec == []


def test_lote_limit(monkeypatch):
    ejec = _preparar_lote(monkeypatch, ["1", "2", "3", "4"], {c: None for c in "1234"})
    assert cv.cmd_corregir_ventas_rf_lote("x.csv", None, 2) == 0
    assert ejec == ["1", "2"]


def test_lote_parada_tras_fallos_seguidos(monkeypatch):
    err = cv.CorreccionError("peta")
    ejec = _preparar_lote(monkeypatch, ["1", "2", "3", "4", "5"], {c: err for c in "12345"})
    assert cv.cmd_corregir_ventas_rf_lote("x.csv", None, None) == 1
    assert ejec == ["1", "2", "3"]  # MAX_FALLOS_SEGUIDOS = 3


def test_lote_candidatos_del_informe(tmp_path):
    inf = tmp_path / "i.csv"
    inf.write_text("codigo;estado\n1;DIF_IMPORTE\n2;OK\n3;DIF_IMPORTE+SIN_RECTIFICATIVA\n4;DIF_IMPORTE\n",
                   encoding="utf-8-sig")
    assert cv._candidatos({"1": 1, "2": 2, "3": 3}, str(inf)) == ["1"]  # el 4 no és al CSV


def test_marcar_en_informe_solo_toca_su_fila_y_conserva_el_resto(tmp_path):
    inf = tmp_path / "i.csv"
    inf.write_text("codigo;estado;detalle\n1;DIF_IMPORTE;a b\n2;OK;\n3;DIF_IMPORTE;c\n",
                   encoding="utf-8-sig")
    assert cv.marcar_en_informe(str(inf), "1", "CORREGIDA") is True
    assert cv.marcar_en_informe(str(inf), "99", "CORREGIDA") is False  # no existeix
    filas = list(__import__("csv").DictReader(inf.open(encoding="utf-8-sig"), delimiter=";"))
    assert [(r["codigo"], r["estado"], r["detalle"], r["correccion"]) for r in filas] == [
        ("1", "DIF_IMPORTE", "a b", "CORREGIDA"), ("2", "OK", "", ""), ("3", "DIF_IMPORTE", "c", "")]
    assert filas[0]["correccion_fecha"] and not filas[1]["correccion_fecha"]
    assert not (tmp_path / "i.tmp").exists()


def test_marcar_en_informe_con_nota_crea_la_columna(tmp_path):
    inf = tmp_path / "i.csv"
    inf.write_text("codigo;estado\n1;FALTA_RECT_DEVOLUCION\n2;OK\n", encoding="utf-8-sig")
    assert cv.marcar_en_informe(str(inf), "1", "REVISADA_MANUAL", "Finanzas pendiente de abono")
    filas = list(__import__("csv").DictReader(inf.open(encoding="utf-8-sig"), delimiter=";"))
    assert (filas[0]["correccion"], filas[0]["nota"]) == ("REVISADA_MANUAL", "Finanzas pendiente de abono")
    assert filas[1]["nota"] == "" and filas[1]["correccion"] == ""
    # sense nota no es toca la columna existent
    assert cv.marcar_en_informe(str(inf), "2", "CORREGIDA")
    filas = list(__import__("csv").DictReader(inf.open(encoding="utf-8-sig"), delimiter=";"))
    assert filas[0]["nota"] == "Finanzas pendiente de abono" and filas[1]["nota"] == ""


def test_candidatos_salta_cualquier_fila_ya_anotada(tmp_path):
    # reprocessar VIES/ERROR crearia pressupostos duplicats: es revisen a mà
    inf = tmp_path / "i.csv"
    inf.write_text("codigo;estado;correccion\n1;DIF_IMPORTE;CORREGIDA\n2;DIF_IMPORTE;VIES_NO_VALIDO\n"
                   "3;DIF_IMPORTE;ERROR\n4;DIF_IMPORTE;ALMACEN_PENDIENTE\n5;DIF_IMPORTE;\n",
                   encoding="utf-8-sig")
    assert cv._candidatos({c: 1 for c in "12345"}, str(inf)) == ["5"]


def test_lote_marca_cada_resultado_en_el_informe(monkeypatch, tmp_path):
    inf = tmp_path / "i.csv"
    inf.write_text("codigo;estado\n1;DIF_IMPORTE\n2;DIF_IMPORTE\n3;DIF_IMPORTE\n",
                   encoding="utf-8-sig")
    _preparar_lote(monkeypatch, ["1", "2", "3"], {
        "1": None, "2": cv.ViesNoValidoError("v"), "3": cv.CorreccionError("peta")})
    cv.cmd_corregir_ventas_rf_lote("x.csv", str(inf), None)
    filas = list(__import__("csv").DictReader(inf.open(encoding="utf-8-sig"), delimiter=";"))
    assert [r["correccion"] for r in filas] == ["CORREGIDA", "VIES_NO_VALIDO", "ERROR"]


def test_lote_primer_ctrl_c_acaba_la_comanda_en_curso_y_para(monkeypatch):
    import signal
    ejec = _preparar_lote(monkeypatch, ["1", "2", "3"], {c: None for c in "123"})
    ejecutadas_real = cv.ejecutar

    def ejecutar(s, c, plan, **kw):
        ejecutadas_real(s, c, plan, **kw)
        if plan["p"]["codigo"] == "1":
            signal.raise_signal(signal.SIGINT)  # Ctrl+C durant la comanda 1
    monkeypatch.setattr(cv, "ejecutar", ejecutar)
    anterior = signal.getsignal(signal.SIGINT)
    cv.cmd_corregir_ventas_rf_lote("x.csv", None, None)
    assert ejec == ["1"]                                   # la 1 s'acaba; la 2 ja no
    assert signal.getsignal(signal.SIGINT) is anterior     # handler restaurat


def test_lote_parada_immediata_marca_interrumpida_y_no_se_reprocesa(monkeypatch, tmp_path):
    inf = tmp_path / "i.csv"
    inf.write_text("codigo;estado\n1;DIF_IMPORTE\n2;DIF_IMPORTE\n", encoding="utf-8-sig")
    _preparar_lote(monkeypatch, ["1", "2"], {"1": None, "2": KeyboardInterrupt()})
    cv.cmd_corregir_ventas_rf_lote("x.csv", str(inf), None)
    filas = list(__import__("csv").DictReader(inf.open(encoding="utf-8-sig"), delimiter=";"))
    assert [r["correccion"] for r in filas] == ["CORREGIDA", "INTERRUMPIDA"]
    assert cv._candidatos({"1": 1, "2": 2}, str(inf)) == []


# --- Mode alternatiu: espanyols sense VIES -------------------------------------------

def test_es_cliente_espanol():
    assert cv.es_cliente_espanol({"cif": "ESB14693865"})
    assert cv.es_cliente_espanol({"cif": "12345678Z", "pais_facturacion_id": 1})
    assert cv.es_cliente_espanol({"cif": "x", "pais_facturacion": {"codigo": "ES"}})
    assert not cv.es_cliente_espanol({"cif": "PT212676202", "pais_facturacion_id": 10})
    assert not cv.es_cliente_espanol({"cif": "FR91485376354"})


def _pres_es(iva=21):
    return {**_pres_iva0(), "iva": iva, "total": 56.40, "total_iva": 68.24,
            "cliente": {"cif": "ES74428524H", "pais_facturacion": {"codigo": "ES"}}}


def _montar_ejecucion_ok(monkeypatch, tmp_path, pres):
    calls = _fake_ejecutar(monkeypatch, tmp_path, (False, "VIES ES74428524H: isValid=False"))
    monkeypatch.setattr(cv.rf, "asignar_direccion", lambda s, c, i, d: pres)
    vieja, nueva = _venta(), _venta(id=200, total=56.40, total_iva=68.24)
    monkeypatch.setattr(cv, "ventas_rf_de_pedido", lambda s, c, cod: [vieja, nueva])
    monkeypatch.setattr(cv, "_gestionar_almacen", lambda *a: calls.append("almacen"))

    def devolucion(s, c, b):
        calls.append("devolucion")
        vieja["es_devolucion"] = [{"id": 1}]
        return {"id": 1}
    monkeypatch.setattr(cv.rf, "crear_devolucion", devolucion)
    return calls, cv.construir_plan(_p(), [_venta()])


def test_por_defecto_el_vies_siempre_se_comprueba_tambien_con_iva(monkeypatch, tmp_path):
    calls, plan = _montar_ejecucion_ok(monkeypatch, tmp_path, _pres_es())
    with pytest.raises(cv.ViesNoValidoError):
        cv.ejecutar(object(), object(), plan)
    assert calls == ["duplicar"]


def test_saltar_vies_solo_para_espanoles_con_iva(monkeypatch, tmp_path):
    calls, plan = _montar_ejecucion_ok(monkeypatch, tmp_path, _pres_es())
    cv.ejecutar(object(), object(), plan, saltar_vies=True)
    assert calls == ["duplicar", "venta", "devolucion", "almacen"]


def test_saltar_vies_no_se_aplica_a_extranjeros_ni_a_iva_0(monkeypatch, tmp_path):
    pres_pt = {**_pres_es(), "iva": 0, "total": 56.40, "total_iva": 56.40,
               "cliente": {"cif": "PT212676202", "pais_facturacion": {"codigo": "PT"}}}
    calls, plan = _montar_ejecucion_ok(monkeypatch, tmp_path, pres_pt)
    plan["p"]["pago"] = 56.40
    with pytest.raises(cv.ViesNoValidoError):          # estranger: el VIES es manté
        cv.ejecutar(object(), object(), plan, saltar_vies=True)
    calls2, plan2 = _montar_ejecucion_ok(monkeypatch, tmp_path, _pres_es(iva=0))
    plan2["p"]["pago"] = 68.24
    with pytest.raises(cv.ViesNoValidoError):          # espanyol amb IVA 0: tampoc se salta
        cv.ejecutar(object(), object(), plan2, saltar_vies=True)


def test_lote_espanyols_sense_vies_necesita_informe():
    assert cv.cmd_corregir_ventas_rf_lote("x.csv", None, None, True) == 1


def test_candidatos_modo_espanyols_solo_las_de_vies(tmp_path):
    inf = tmp_path / "i.csv"
    inf.write_text("codigo;estado;correccion\n1;DIF_IMPORTE;VIES_NO_VALIDO\n2;DIF_IMPORTE;CORREGIDA\n"
                   "3;DIF_IMPORTE;\n4;DIF_IMPORTE;ERROR\n", encoding="utf-8-sig")
    peds = {c: 1 for c in "1234"}
    assert cv._candidatos(peds, str(inf), solo_vies=True) == ["1"]
    assert cv._candidatos(peds, str(inf)) == ["3"]      # el mode normal no les toca


# --- Rectificar ventes antigues (SIN_RECTIFICATIVA) ----------------------------------

def _par_4792092():
    vieja = _venta(id=67975, total=16.68, total_iva=20.18, codigo_pedido="4792092")
    nueva = _venta(id=68614, total=13.90, total_iva=16.82, codigo_pedido="4792092")
    return vieja, nueva


def _p_4792092():
    return _p(13.90, 16.82, codigo="4792092")


def test_plan_rectificar_solo_la_antigua_sin_rectificativa():
    vieja, nueva = _par_4792092()
    assert cv.construir_plan_rectificar(_p_4792092(), [vieja, nueva]) == [vieja]
    vieja["es_devolucion"] = [{"id": 1}]  # ja rectificada -> estat OK -> no s'actua
    with pytest.raises(cv.CorreccionNoAplicable, match="estat OK"):
        cv.construir_plan_rectificar(_p_4792092(), [vieja, nueva])


def test_plan_rectificar_rechaza_otros_estados_y_casos_no_netos():
    vieja, nueva = _par_4792092()
    with pytest.raises(cv.CorreccionNoAplicable, match="només SIN_RECTIFICATIVA"):
        cv.construir_plan_rectificar(_p(99.0, 120.0, codigo="4792092"), [vieja, nueva])  # DIF_IMPORTE
    vieja["total_envio"] = "7.60"
    with pytest.raises(cv.CorreccionNoAplicable, match="total_envio"):
        cv.construir_plan_rectificar(_p_4792092(), [vieja, nueva])
    vieja, nueva = _par_4792092()
    vieja["piezas"][0]["precio_venta"] = 10.00  # la suma no quadra amb el total
    with pytest.raises(cv.CorreccionNoAplicable, match="no quadra"):
        cv.construir_plan_rectificar(_p_4792092(), [vieja, nueva])


def test_plan_rectificar_anuladas_rectifica_la_vigente():
    v = _venta(id=73075, total=33.08, total_iva=40.03, codigo_pedido="4943292")
    p = _p(33.08, 40.03, codigo="4943292", anulado=True)
    assert cv.construir_plan_rectificar(p, [v], anuladas=True) == [v]
    with pytest.raises(cv.CorreccionNoAplicable, match="només SIN_RECTIFICATIVA"):
        cv.construir_plan_rectificar(p, [v])           # mode normal: no és el seu cas
    p2 = _p(33.08, 40.03, codigo="4943292")            # no anul·lada -> estat OK
    with pytest.raises(cv.CorreccionNoAplicable, match="només FALTA_RECT_ANULADA"):
        cv.construir_plan_rectificar(p2, [v], anuladas=True)
    v["total_envio"] = "7.60"
    with pytest.raises(cv.CorreccionNoAplicable, match="total_envio"):
        cv.construir_plan_rectificar(p, [v], anuladas=True)


def _montar_rectificar(monkeypatch, tmp_path):
    vieja, nueva = _par_4792092()
    monkeypatch.setattr(cv, "leer_csv", lambda path: {"4792092": _p_4792092()})
    monkeypatch.setattr(cv, "ventas_rf_de_pedido", lambda s, c, cod: [vieja, nueva])
    monkeypatch.setattr(cv, "_audit_log", lambda e: None)
    monkeypatch.setattr("builtins.input", lambda prompt="": "SI")
    cuerpos: list[dict] = []

    def devolucion(s, c, b):
        cuerpos.append(b)
        vieja["es_devolucion"] = [{"id": 9}]
        return {"id": 9}
    monkeypatch.setattr(cv.rf, "crear_devolucion", devolucion)
    return vieja, cuerpos


def test_rectificar_genera_la_devolucion_y_marca_el_informe(monkeypatch, tmp_path):
    inf = tmp_path / "i.csv"
    inf.write_text("codigo;estado\n4792092;SIN_RECTIFICATIVA\n", encoding="utf-8-sig")
    vieja, cuerpos = _montar_rectificar(monkeypatch, tmp_path)
    assert cv.cmd_rectificar_ventas_rf("x.csv", ["4792092"], str(inf), False) == 0
    assert len(cuerpos) == 1
    assert cuerpos[0]["venta_id"] == 67975 and cuerpos[0]["total"] == 16.68
    assert cuerpos[0]["piezas"][0]["cancelar_envio"] is False
    filas = list(__import__("csv").DictReader(inf.open(encoding="utf-8-sig"), delimiter=";"))
    assert filas[0]["correccion"] == "RECTIFICADA"


def test_rectificar_dry_run_y_cancelacion_no_escriben(monkeypatch, tmp_path):
    vieja, cuerpos = _montar_rectificar(monkeypatch, tmp_path)
    assert cv.cmd_rectificar_ventas_rf("x.csv", ["4792092"], None, True) == 0
    monkeypatch.setattr("builtins.input", lambda prompt="": "no")
    assert cv.cmd_rectificar_ventas_rf("x.csv", ["4792092"], None, False) == 1
    assert cuerpos == []


def test_presupuestos_sin_codigo_pedido_se_reconocen_por_la_pieza(monkeypatch):
    # 4747640: pressupost creat a mà (sense codigo_pedido): abans no es trobava mai
    filas = [
        {"id": 1, "codigo_pedido": None, "plataforma_id": None,
         "piezas": [{"id_referencia_plataforma": "669158"}]},          # el de la peça
        {"id": 2, "codigo_pedido": None, "piezas": [{"id_referencia_plataforma": "999"}]},  # altra peça
        {"id": 3, "codigo_pedido": "4747640", "plataforma_id": 3, "piezas": []},           # per codi
        {"id": 4, "codigo_pedido": "ALTRE", "plataforma_id": 3,
         "piezas": [{"id_referencia_plataforma": "669158"}]},          # d'una altra comanda
    ]
    monkeypatch.setattr(cv.rf, "buscar_presupuestos", lambda s, c, ref: filas)
    assert [x["id"] for x in cv._presupuestos_del_pedido(None, None, "669158", "4747640")] == [1, 3]


def test_comprobar_vies_error_de_consulta_cuenta_como_no_verificado(monkeypatch):
    import src.lib.vies as vies

    def boom(cif, pais=""):
        raise vies.ViesError("VIES no disponible")
    monkeypatch.setattr(vies, "validar", boom)
    ok, det = cv.comprobar_vies_presupuesto(_pres_iva0())
    assert ok is False and "no disponible" in det


def test_user_id_de_token():
    import base64, json
    import src.marketplaces.almacen.client as al
    payload = base64.urlsafe_b64encode(json.dumps({"sub": "abc-123"}).encode()).decode().rstrip("=")
    assert al.user_id_de_token(f"h.{payload}.s") == "abc-123"
    with pytest.raises(al.AlmacenError):
        al.user_id_de_token("sense-punts")
