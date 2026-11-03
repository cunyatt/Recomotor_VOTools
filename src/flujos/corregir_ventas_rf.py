"""Corregeix una venda RecambioFacil amb DIF_IMPORTE (import del CRM diferent
del CSV de RF): duplica el pressupost, hi posa el preu correcte, genera la
venda nova i rectifica la errònia.

Flux (captures reals 20/10/2026, veure src/crm/vo_rf.py):
  1. duplicar el pressupost de la venda errònia
  2. localitzar el pressupost nou (cerca per id_referencia_plataforma, diferència
     d'ids abans/després — la cerca és àmplia)
  3. posar-li la direccion_envio_id de la venda errònia (el duplicat surt sense)
  4. si cal, canviar precio_venta de la peça = "Total (sin IVA)" del CSV
  5. comprovar total == CSV sin IVA i total_iva == "Importe RF pago" (±1 cèntim);
     si no quadra, ATURA abans de generar la venda
  5b. VIES: el NIF-IVA del client ha de donar isValid=true (sigui amb IVA o sense);
     si no, NO es genera la venda, no es rectifica res i s'anota a
     %APPDATA%/RecomotorAHK/ventas_rf_pendientes_vies.csv (en lot, se salta a la
     comanda següent)
  6. generar la venda nova
  7. rectificar la venda errònia (devolució total) — l'últim pas, el més difícil
     de desfer
  8. tornar a avaluar: ha de quedar "OK"
  9-11. Almacén: la venda nova hi crea un pedido (origin_id = id de la venda nova,
     estat Pendiente de descarga). Es busca per id_referencia_plataforma, es marca
     com a descarregat i s'elimina (el material ja va sortir amb la venda errònia).
     Si falla, el CRM ja està corregit: s'avisa perquè es faci a mà.

Abast actual (la resta s'atura amb un missatge, per tractar-ho a mà): la venda
errònia ha d'estar NOMÉS en DIF_IMPORTE, amb una sola peça d'1 unitat, sense
transport/casc/descompte i sense rectificativa.
"""
from __future__ import annotations

import csv
import re
import signal
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import httpx

import src.crm.vo_client as vc
import src.crm.vo_rf as rf
import src.lib.vies as vies
import src.marketplaces.almacen.client as al
from src.flujos.marcar_enviado import _audit_log
from src.lib.credencials import appdata_dir
from src.flujos.ventas_rf import (RF_PLATAFORMA_ID, evaluar, igual, leer_csv,
                                  ventas_rf_de_pedido)

TIPO_DEVOLUCION_TOTAL = 2  # captura real: rectificativa total


class CorreccionNoAplicable(RuntimeError):
    """La comanda no entra en l'abast d'aquesta correcció (motiu al missatge)."""


class CorreccionError(RuntimeError):
    """Un pas ha fallat o el resultat no quadra amb el CSV."""


class ViesNoValidoError(CorreccionError):
    """Pressupost amb IVA 0% però el VIES no valida el NIF-IVA del client."""


def _pendientes_vies_path() -> Path:
    return appdata_dir() / "ventas_rf_pendientes_vies.csv"


def es_cliente_espanol(cliente: dict) -> bool:
    """CIF amb prefix ES o país de facturació Espanya (id 1 / codi ES)."""
    cif = re.sub(r"[\s.\-]", "", str(cliente.get("cif") or "").upper())
    pais = cliente.get("pais_facturacion") or {}
    return (cif.startswith("ES") or cliente.get("pais_facturacion_id") == 1
            or str(pais.get("codigo") or "").upper() == "ES")


def comprobar_vies_presupuesto(pres: dict) -> tuple[bool, str]:
    """(vàlid, detall) pel client del pressupost. Qualsevol error de consulta
    compta com a NO verificat."""
    cliente = pres.get("cliente") or {}
    pais = (cliente.get("pais_facturacion") or {}).get("codigo", "")
    if not pais and cliente.get("pais_facturacion_id") == 1:
        pais = "ES"  # a la vista de la venda només hi ha l'id del país (1 = Espanya)
    try:
        return vies.validar(cliente.get("cif", ""), pais)
    except vies.ViesError as e:
        return False, str(e)


def _anotar_pendiente_vies(plan: dict, presupuesto_id: int, detalle: str) -> Path:
    """Apunta la comanda que no s'ha pogut generar per culpa del VIES."""
    path = _pendientes_vies_path()
    nuevo = not path.exists()
    with path.open("a", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f, delimiter=";")
        if nuevo:
            w.writerow(["fecha", "codigo_pedido", "presupuesto_nuevo", "venta_erronea", "detalle"])
        w.writerow([datetime.now(timezone.utc).isoformat(timespec="seconds"),
                    plan["p"]["codigo"], presupuesto_id, plan["vieja"]["id"], detalle])
    return path


# --- Pla (pur, sense xarxa) ---------------------------------------------------

def construir_plan(p: dict, ventas: list[dict]) -> dict:
    ev = evaluar(p, ventas)
    if ev["estado"] == "OK":
        raise CorreccionNoAplicable("ja és correcta (OK), no cal fer res")
    if ev["estado"] != "DIF_IMPORTE":
        raise CorreccionNoAplicable(
            f"estat {ev['estado']} (només es corregeix DIF_IMPORTE sol): {ev['detalle']}")

    vieja = ventas[-1]
    if vieja.get("es_devolucion"):
        raise CorreccionNoAplicable("la venda vigent ja té rectificativa")
    piezas = vieja.get("piezas") or []
    if not piezas:
        raise CorreccionNoAplicable("la venda no té peces")
    for pz in piezas:
        unidades = int((pz.get("venta_relationship") or {}).get("unidades") or 1)
        if unidades != 1:
            raise CorreccionNoAplicable(f"{unidades} unitats a la peça {pz.get('id')} (només s'admet 1)")
    for k in ("total_envio", "total_casco", "total_descuento"):
        if float(vieja.get(k) or 0) != 0:
            raise CorreccionNoAplicable(f"{k}={vieja.get(k)} ≠ 0 (cal fer-ho a mà)")
    if not vieja.get("direccion_envio_id"):
        raise CorreccionNoAplicable("la venda no té direccion_envio_id")
    if not vieja.get("presupuesto_id"):
        raise CorreccionNoAplicable("la venda no té presupuesto_id")

    # preu nou de cada peça: 1 peça = Total sin IVA; diverses = "Precio unidad" del CSV
    # creuat per id_referencia_plataforma ("Denominación"), i la suma ha de quadrar
    ids = [str(pz.get("id_referencia_plataforma") or "") for pz in piezas]
    if len(piezas) == 1:
        nuevos = [round(p["total"], 2)]
    else:
        if len(set(ids)) != len(ids):
            raise CorreccionNoAplicable(f"id_referencia_plataforma repetit a la venda ({ids})")
        lineas = p.get("lineas") or {}
        if p.get("lineas_conflicto") or any(i not in lineas for i in ids):
            raise CorreccionNoAplicable(
                f"les peces del CRM {ids} no coincideixen amb les línies del CSV {sorted(lineas)}")
        nuevos = [round(lineas[i], 2) for i in ids]
        if abs(sum(nuevos) - p["total"]) > 0.0101 * len(nuevos):
            raise CorreccionNoAplicable(
                f"la suma dels preus del CSV ({sum(nuevos):.2f}) no quadra amb el total ({p['total']:.2f})")

    lista = [{"pieza": pz, "id_ref": i, "precio_actual": float(pz.get("precio_venta") or 0),
              "precio_nuevo": n} for pz, i, n in zip(piezas, ids, nuevos)]
    return {"p": p, "vieja": vieja, "piezas": lista,
            "id_ref": ids[0],  # per cercar el pressupost/pedido nou (el duplicat les té totes)
            "presupuesto_id": int(vieja["presupuesto_id"]),
            "direccion_envio_id": int(vieja["direccion_envio_id"]),
            "precio_nuevo": round(sum(nuevos), 2),
            "precio_actual": round(sum(x["precio_actual"] for x in lista), 2),
            "evaluacion": ev}


def cuerpo_devolucion(vieja: dict, piezas: list[dict]) -> dict:
    """Rectificativa total d'una venda (captures reals d'1 i 2 peces): una entrada
    a `piezas` per peça. `cancelar_envio` SEMPRE false: a true envia un correu."""
    return {
        "concepto": "",
        "total": round(float(vieja["total"]), 2),
        "total_envio": 0, "total_casco": 0, "total_envio_devolucion": 0,
        "venta_id": vieja["id"], "tipo_devolucion_id": TIPO_DEVOLUCION_TOTAL,
        "piezas": [{
            "pieza_id": pz["id"], "envio": True, "cancelar_envio": False,
            "importe": round(float(pz["precio_venta"]), 2),
            "importe_envio": "0.00", "unidades": 1, "casco": False,
            "importe_casco": 0, "envio_devolucion": False,
            "importe_envio_devolucion": "0"} for pz in piezas],
    }


def cuerpo_pieza(pieza_resp: dict, presupuesto_id: int, precio: float) -> dict:
    """Cos del POST /piezas/{id}: la peça tal com la torna el pressupost, amb el
    preu nou i els camps que la UI hi afegeix (captura real)."""
    c = dict(pieza_resp)
    rel = pieza_resp.get("presupuesto_relationship") or {}
    tp = pieza_resp.get("tipo_pieza") or {}
    c.update({
        "precio_venta": precio,
        "unidades": rel.get("unidades", 1),
        "proveedor_id": (pieza_resp.get("proveedor") or {}).get("id"),
        "presupuesto_id": presupuesto_id,
        "familia_tipo_pieza_id": tp.get("familia_tipo_pieza_id"),
        "integraciones": "",
    })
    return c


def _cuadra(pres: dict, p: dict) -> bool:
    ok = igual(float(pres["total"]), p["total"])
    if p["pago"]:
        ok = ok and igual(float(pres["total_iva"]), p["pago"])
    return ok


def _presupuestos_del_pedido(sesion, cli, id_ref: str, codigo: str) -> list[dict]:
    """Resultats de la cerca que són d'aquesta comanda: amb el seu `codigo_pedido`, o —si el
    pressupost es va crear a mà i no en porta— que continguin la peça (id_ref). Després de
    duplicar es exigeix exactament 1 pressupost NOU (diferència d'ids), així que no hi ha
    risc de confondre'n un altre."""
    def del_pedido(x: dict) -> bool:
        cod = str(x.get("codigo_pedido") or "")
        if cod:
            return cod == codigo and x.get("plataforma_id") in (RF_PLATAFORMA_ID, None)
        return any(str(pz.get("id_referencia_plataforma")) == id_ref for pz in x.get("piezas") or [])
    return [x for x in rf.buscar_presupuestos(sesion, cli, id_ref) if del_pedido(x)]


# --- Execució ---------------------------------------------------------------

def _log(codigo: str, paso: str, **kw) -> None:
    _audit_log({"accio": "corregir_venta_rf", "pedido": codigo, "pas": paso, **kw})


ALMACEN_INTENTOS = 10          # la cua d'Almacén triga a crear el pedido
ALMACEN_ESPERA_S = 3
ALMACEN_PAUSA_TRAS_DESCARGAR_S = 10  # descargar activa un procés en segon pla


class AlmacenPendienteError(CorreccionError):
    """El CRM ja està corregit però el pas d'Almacén no s'ha pogut completar."""


def elegir_pedido_almacen(rows: list[dict], codigo: str, venta_id: int) -> dict | None:
    """El pedido d'Almacén de la venda NOVA: mateix codigo_pedido, origin_id =
    id de la venda (no el de l'antiga) i encara Pendiente de descarga."""
    for r in rows:
        if (str(r.get("codigo_pedido") or "") == codigo
                and r.get("origin_id") == venta_id
                and (r.get("estado") or {}).get("id") == al.ESTADO_PENDIENTE_DESCARGA):
            return r
    return None


def _gestionar_almacen(sesion, cli, plan: dict, venta_id: int) -> None:
    codigo = plan["p"]["codigo"]
    print("  9. Almacén: cercant la comanda nova...")
    ped = None
    for intento in range(ALMACEN_INTENTOS):
        ped = elegir_pedido_almacen(
            al.buscar_pedidos_por_referencia(sesion, cli, plan["id_ref"], 0), codigo, venta_id)
        if ped:
            break
        time.sleep(ALMACEN_ESPERA_S)
    if ped is None:
        raise AlmacenPendienteError(
            f"Almacén: no apareix el pedido de la venda {venta_id} (id_ref {plan['id_ref']}) "
            "després d'esperar. Descarrega'l i elimina'l a mà.")
    print(f"     pedido {ped['id']} ({ped.get('numero_presupuesto')})")

    print("  10. Almacén: marcant com a descarregat...")
    al.descargar_pedido(sesion, cli, ped["id"])
    _log(codigo, "almacen_descargado", pedido=ped["id"], venta=venta_id)
    time.sleep(ALMACEN_PAUSA_TRAS_DESCARGAR_S)

    print("  11. Almacén: eliminant la comanda...")
    al.eliminar_pedido(sesion, cli, ped["id"])
    _log(codigo, "almacen_eliminado", pedido=ped["id"], venta=venta_id)


def ejecutar(sesion, cli, plan: dict, *, saltar_vies: bool = False) -> None:
    p, vieja = plan["p"], plan["vieja"]
    codigo = p["codigo"]

    antes ={x["id"] for x in _presupuestos_del_pedido(sesion, cli, plan["id_ref"], codigo)}
    print(f"  1. Duplicant pressupost {plan['presupuesto_id']}...")
    rf.duplicar_presupuesto(sesion, cli, plan["presupuesto_id"])
    _log(codigo, "duplicar", presupuesto=plan["presupuesto_id"])

    nuevos = [x for x in _presupuestos_del_pedido(sesion, cli, plan["id_ref"], codigo)
              if x["id"] not in antes]
    if len(nuevos) != 1:
        raise CorreccionError(
            f"després de duplicar s'esperava 1 pressupost nou i n'hi ha {len(nuevos)} "
            f"({[x['id'] for x in nuevos]}). Revisa'l a mà.")
    nuevo_id = nuevos[0]["id"]
    print(f"  2. Pressupost nou: {nuevo_id} ({nuevos[0].get('numero')})")

    print(f"  3. Assignant adreça d'enviament {plan['direccion_envio_id']}...")
    pres = rf.asignar_direccion(sesion, cli, nuevo_id, plan["direccion_envio_id"])
    _log(codigo, "direccion", presupuesto=nuevo_id, direccion=plan["direccion_envio_id"])

    if _cuadra(pres, p):
        print("  4. Preu ja correcte, no es toca.")
    else:
        por_ref = {str(pz.get("id_referencia_plataforma")): pz for pz in pres.get("piezas") or []}
        for item in plan["piezas"]:
            nueva = por_ref.get(item["id_ref"])
            if nueva is None:
                raise CorreccionError(
                    f"el pressupost {nuevo_id} no té la peça {item['id_ref']}. Revisa'l a mà.")
            if igual(float(nueva.get("precio_venta") or 0), item["precio_nuevo"]):
                continue
            print(f"  4. Preu de la peça {nueva['id']} ({item['id_ref']}): "
                  f"{nueva.get('precio_venta')} -> {item['precio_nuevo']}")
            pres = rf.actualizar_pieza(
                sesion, cli, nueva["id"], cuerpo_pieza(nueva, nuevo_id, item["precio_nuevo"]))
            _log(codigo, "precio", presupuesto=nuevo_id, pieza=nueva["id"],
                 precio=item["precio_nuevo"])

    print(f"  5. Comprovació: total={pres.get('total')} (CSV {p['total']:.2f}), "
          f"total_iva={pres.get('total_iva')} (CSV {p['pago']:.2f})")
    if not _cuadra(pres, p):
        _log(codigo, "verificacio", resultat="NO_QUADRA", presupuesto=nuevo_id)
        raise CorreccionError(
            f"el pressupost {nuevo_id} no quadra amb el CSV; NO es genera la venda. "
            "Revisa'l a mà (el pressupost duplicat queda sense acceptar).")

    # VIES sempre (amb IVA o sense): si el NIF-IVA no és vàlid no es genera la venda.
    # Només el mode `--espanyols-sense-vies` ho omet, i només per a clients espanyols
    # amb IVA (els autònoms/particulars espanyols no són al VIES).
    if saltar_vies and es_cliente_espanol(pres.get("cliente") or {}) and float(pres.get("iva") or 0) > 0:
        print("  5b. VIES omès (client espanyol amb IVA, mode --espanyols-sense-vies)")
        _log(codigo, "vies_omitido", presupuesto=nuevo_id)
    else:
        ok_vies, det_vies = comprobar_vies_presupuesto(pres)
        print(f"  5b. {det_vies}")
        if not ok_vies:
            path = _anotar_pendiente_vies(plan, nuevo_id, det_vies)
            _log(codigo, "vies_no_valido", presupuesto=nuevo_id, detalle=det_vies)
            raise ViesNoValidoError(
                f"NO es genera la venda: {det_vies}. No s'ha rectificat res; el pressupost "
                f"{nuevo_id} queda sense acceptar. Anotat a {path}")

    print("  6. Generant venda...")
    rf.crear_venta(sesion, cli, nuevo_id, codigo)
    _log(codigo, "venta", presupuesto=nuevo_id)

    print(f"  7. Rectificant la venda errònia {vieja['id']} ({vieja.get('numero')})...")
    dev = rf.crear_devolucion(
        sesion, cli, cuerpo_devolucion(vieja, [x["pieza"] for x in plan["piezas"]]))
    _log(codigo, "rectificativa", venta=vieja["id"], devolucion=dev.get("id"))

    ventas = ventas_rf_de_pedido(sesion, cli, codigo)
    ev = evaluar(p, ventas)
    print(f"  8. Resultat: {ev['estado']}  (venda vigent {ev['vo_id']} {ev['vo_numero']})")
    _log(codigo, "final", estado=ev["estado"], venta=ev["vo_id"])
    if ev["estado"] != "OK":
        raise CorreccionError(f"estat final {ev['estado']}: {ev['detalle']}")

    try:
        _gestionar_almacen(sesion, cli, plan, int(ev["vo_id"]))
    except al.AlmacenError as e:
        raise AlmacenPendienteError(f"el CRM està corregit però Almacén ha fallat: {e}") from e


def _mostrar_plan(plan: dict) -> None:
    p, vieja = plan["p"], plan["vieja"]
    print(f"\n  Comanda RF           : {p['codigo']}")
    print(f"  Venda errònia        : {vieja['id']} ({vieja.get('numero')})  "
          f"total={vieja['total']}  total_iva={vieja['total_iva']}")
    print(f"  CSV                  : sin IVA={p['total']:.2f}  con IVA={p['pago']:.2f}")
    for it in plan["piezas"]:
        pz = it["pieza"]
        print(f"  Peça                 : {pz['id']} {pz.get('referencia_pieza')} "
              f"(id_ref {it['id_ref']})  precio_venta {it['precio_actual']} -> {it['precio_nuevo']}")
    print(f"  Pressupost origen    : {plan['presupuesto_id']}   adreça: {plan['direccion_envio_id']}")
    print(f"  Diferència detectada : {plan['evaluacion']['detalle']}")


def cmd_corregir_ventas_rf(codigo: str, csv_path: str, dry_run: bool,
                           espanyol_sense_vies: bool = False) -> int:
    codigo = str(codigo).strip()
    try:
        pedidos = leer_csv(Path(csv_path))
    except (OSError, StopIteration) as e:
        print(f"ERROR: no es pot llegir el CSV {csv_path}: {e}", file=sys.stderr)
        return 1
    p = pedidos.get(codigo)
    if p is None:
        print(f"ERROR: el codi {codigo} no és al CSV.", file=sys.stderr)
        return 1

    sesion = vc.SesionVO()
    with httpx.Client(timeout=60.0) as cli:
        print(f"Consultant el CRM per a {codigo}...")
        try:
            ventas = ventas_rf_de_pedido(sesion, cli, codigo)
            plan = construir_plan(p, ventas)
        except vc.SinCredencialesVOError as e:
            print(f"\n⚠ {e}", file=sys.stderr)
            return 1
        except CorreccionNoAplicable as e:
            print(f"No s'actua sobre {codigo}: {e}")
            return 0
        except Exception as e:  # noqa: BLE001
            print(f"ERROR consultant el CRM: {e}", file=sys.stderr)
            return 1

        _mostrar_plan(plan)
        print("\n  Passos: duplicar pressupost -> adreça -> preu -> comprovar import "
              "-> generar venda -> rectificar la errònia\n"
              "          -> Almacén: cercar el pedido nou -> descarregar -> eliminar")
        _, det = comprobar_vies_presupuesto({"cliente": plan["vieja"].get("cliente") or {}})
        print(f"\n  VIES (client de la venda errònia) -> {det}")
        print("  Cos de la rectificativa que s'enviaria:")
        print(f"    {cuerpo_devolucion(plan['vieja'], [x['pieza'] for x in plan['piezas']])}")

        if dry_run:
            print("\n[--dry-run] No s'ha escrit res al CRM.")
            return 0

        resp = input(f"\n¿Corregir la comanda {codigo} al CRM? Escriu SI per confirmar: ")
        if resp.strip().upper() != "SI":
            print("Cancel·lat, no s'ha escrit res.")
            return 1

        try:
            ejecutar(sesion, cli, plan, saltar_vies=espanyol_sense_vies)
        except (CorreccionError, rf.VOEscrituraError) as e:
            _log(codigo, "error", error=str(e))
            print(f"\nERROR: {e}", file=sys.stderr)
            return 1

    print(f"\n✔ Comanda {codigo} corregida.")
    return 0


# --- Lot ----------------------------------------------------------------------

MAX_FALLOS_SEGUIDOS = 3  # parada de seguretat: probablement un problema sistèmic


COLS_CORRECCION = ("correccion", "correccion_fecha")
_YA_CORREGIDAS = ("CORREGIDA", "ALMACEN_PENDIENTE")  # el CRM ja està corregit


def marcar_en_informe(informe_path: str, codigo: str, resultado: str,
                      nota: str | None = None) -> bool:
    """Apunta el resultat d'una comanda a l'informe (columnes `correccion` i
    `correccion_fecha`; i `nota` si es dona). Escriu a un fitxer temporal i el
    substitueix; si l'informe és obert/bloquejat (Excel) avisa i retorna False."""
    path = Path(informe_path)
    try:
        with path.open(encoding="utf-8-sig", newline="") as f:
            lector = csv.DictReader(f, delimiter=";")
            campos = list(lector.fieldnames or [])
            filas = list(lector)
        for c in COLS_CORRECCION + (("nota",) if nota is not None else ()):
            if c not in campos:
                campos.append(c)
        ahora = datetime.now(timezone.utc).isoformat(timespec="seconds")
        hit = False
        for r in filas:
            if r.get("codigo") == codigo:
                r["correccion"], r["correccion_fecha"] = resultado, ahora
                if nota is not None:
                    r["nota"] = nota
                hit = True
        if not hit:
            return False
        tmp = path.with_suffix(".tmp")
        with tmp.open("w", encoding="utf-8-sig", newline="") as f:
            w = csv.DictWriter(f, fieldnames=campos, delimiter=";", extrasaction="ignore")
            w.writeheader()
            w.writerows(filas)
        tmp.replace(path)
        return True
    except OSError as e:
        print(f"  ⚠ no s'ha pogut apuntar {codigo}={resultado} a l'informe ({e}); "
              "tanca'l si és obert i apunta-ho a mà.", file=sys.stderr)
        return False


def _candidatos(pedidos: dict, informe_path: str | None, solo_vies: bool = False) -> list[str]:
    """Codis a mirar: les files DIF_IMPORTE de l'informe (si es dona) o tots els
    del CSV. Es salta QUALSEVOL fila ja anotada a `correccion` (corregida, VIES no
    vàlid, error...): reprocessar-les crearia pressupostos duplicats; les que han
    fallat es revisen a mà (i, si cal, es buida la casella per reintentar-les)."""
    if not informe_path:
        return list(pedidos)
    with open(informe_path, encoding="utf-8-sig", newline="") as f:
        filas = list(csv.DictReader(f, delimiter=";"))
    if solo_vies:  # mode --espanyols-sense-vies: només les que van quedar per VIES
        return [r["codigo"] for r in filas if r["estado"] == "DIF_IMPORTE"
                and r["codigo"] in pedidos and (r.get("correccion") or "") == "VIES_NO_VALIDO"]
    return [r["codigo"] for r in filas
            if r["estado"] == "DIF_IMPORTE" and r["codigo"] in pedidos
            and not (r.get("correccion") or "").strip()]


def cmd_corregir_ventas_rf_lote(csv_path: str, informe_path: str | None, limit: int | None,
                                espanyols_sense_vies: bool = False) -> int:
    """`espanyols_sense_vies`: mode alternatiu per a les comandes que van quedar
    `VIES_NO_VALIDO` de l'informe i el client de les quals és espanyol amb IVA (els
    autònoms/particulars no són al VIES): es corregeixen sense consultar el VIES. Els
    clients no espanyols se salten (el VIES es fa a mà). Requereix --informe."""
    if espanyols_sense_vies and not informe_path:
        print("ERROR: --espanyols-sense-vies necessita --informe.", file=sys.stderr)
        return 1
    try:
        pedidos = leer_csv(Path(csv_path))
        candidatos = _candidatos(pedidos, informe_path, solo_vies=espanyols_sense_vies)
    except (OSError, StopIteration, KeyError) as e:
        print(f"ERROR llegint el CSV/informe: {e}", file=sys.stderr)
        return 1

    sesion = vc.SesionVO()
    planes: list[dict] = []
    saltadas: list[tuple[str, str]] = []
    with httpx.Client(timeout=60.0) as cli:
        print(f"{len(candidatos)} comandes candidates; preparant els plans (només lectura)...")
        try:
            for cod in candidatos:
                if limit and len(planes) >= limit:
                    break
                try:
                    plan_c = construir_plan(pedidos[cod], ventas_rf_de_pedido(sesion, cli, cod))
                    if espanyols_sense_vies and not es_cliente_espanol(plan_c["vieja"].get("cliente") or {}):
                        raise CorreccionNoAplicable("client no espanyol: el VIES es fa a mà")
                    planes.append(plan_c)
                except CorreccionNoAplicable as e:
                    saltadas.append((cod, str(e)))
                except vc.SinCredencialesVOError as e:
                    print(f"\n⚠ {e}", file=sys.stderr)
                    return 1
                except Exception as e:  # noqa: BLE001
                    saltadas.append((cod, f"error consultant el CRM: {e}"))
        except KeyboardInterrupt:
            print("\nInterromput durant la preparació; no s'ha escrit res.")
            return 1

        if saltadas:
            motivos: dict[str, list[str]] = {}
            for cod_s, m in saltadas:
                motivos.setdefault(m.split(":")[0].split(" (")[0][:60], []).append(cod_s)
            print(f"\nSaltades ({len(saltadas)}), per motiu:")
            for m, cods in sorted(motivos.items(), key=lambda kv: -len(kv[1])):
                resto = f" … (+{len(cods) - 8})" if len(cods) > 8 else ""
                print(f"  {len(cods):>4}  {m}: {', '.join(cods[:8])}{resto}")
        if not planes:
            print("\nCap comanda per corregir.")
            return 0

        print(f"\nA CORREGIR ({len(planes)}):")
        for pl in planes:
            print(f"  {pl['p']['codigo']:<9} {pl['vieja'].get('numero', ''):<12} "
                  f"{pl['precio_actual']:>8.2f} -> {pl['precio_nuevo']:>8.2f}")

        pas_vies = "SENSE VIES (clients espanyols)" if espanyols_sense_vies else "VIES"
        resp = input(f"\n¿Corregir {len(planes)} comanda(es) al CRM (cada una: duplicar, {pas_vies}, venda "
                     "nova, rectificativa, Almacén)? Escriu SI per confirmar: ")
        if resp.strip().upper() != "SI":
            print("Cancel·lat, no s'ha escrit res.")
            return 1

        ok: list[str] = []
        vies_ko: list[str] = []
        almacen_pend: list[str] = []
        fallos: list[tuple[str, str]] = []
        ya_hechas: list[str] = []
        seguidos = 0

        def _marca(cod: str, resultado: str) -> None:
            if informe_path:
                marcar_en_informe(informe_path, cod, resultado)

        # Ctrl+C: el primer acaba la comanda en curs i s'atura; el segon és immediat
        parar = {"v": False}
        cod = None
        old_handler = signal.getsignal(signal.SIGINT)

        def _sigint(sig, frame):
            if parar["v"]:
                raise KeyboardInterrupt
            parar["v"] = True
            print("\n⏸ Ctrl+C rebut: s'acabarà la comanda en curs i després s'aturarà. "
                  "Un altre Ctrl+C = parada immediata (pot deixar la comanda a mitges).")
        signal.signal(signal.SIGINT, _sigint)

        try:
            for n, plan in enumerate(planes, 1):
                cod = plan["p"]["codigo"]
                print(f"\n[{n}/{len(planes)}] {cod}")
                try:  # re-avalua en viu: pot haver canviat des de la preparació
                    plan = construir_plan(plan["p"], ventas_rf_de_pedido(sesion, cli, cod))
                    ejecutar(sesion, cli, plan, saltar_vies=espanyols_sense_vies)
                    ok.append(cod)
                    _marca(cod, "CORREGIDA")
                    seguidos = 0
                except CorreccionNoAplicable as e:
                    print(f"  s'omet: {e}")
                    ya_hechas.append(cod)
                except ViesNoValidoError as e:
                    print(f"  VIES: {e}")
                    vies_ko.append(cod)
                    _marca(cod, "VIES_NO_VALIDO")
                    seguidos = 0
                except AlmacenPendienteError as e:
                    _log(cod, "error", error=str(e))
                    print(f"  ⚠ {e}", file=sys.stderr)
                    almacen_pend.append(cod)
                    _marca(cod, "ALMACEN_PENDIENTE")
                    seguidos += 1
                except (CorreccionError, rf.VOEscrituraError, al.AlmacenError) as e:
                    _log(cod, "error", error=str(e))
                    print(f"  ERROR: {e}", file=sys.stderr)
                    fallos.append((cod, str(e)))
                    _marca(cod, "ERROR")
                    seguidos += 1
                if seguidos >= MAX_FALLOS_SEGUIDOS:
                    print(f"\nPARADA: {MAX_FALLOS_SEGUIDOS} fallades seguides; revisa abans de continuar.",
                          file=sys.stderr)
                    break
                if parar["v"]:
                    print("\nAturat a petició: la comanda en curs s'ha acabat sencera.")
                    break
        except KeyboardInterrupt:
            print("\nParada immediata.")
            if cod:
                _marca(cod, "INTERRUMPIDA")
                print(f"  ⚠ La comanda {cod} pot haver quedat a mitges (pressupost duplicat, venda "
                      "sense rectificar o pedido d'Almacén sense eliminar): revisa-la a mà. "
                      "Queda anotada com INTERRUMPIDA i no es reprocessarà sola.", file=sys.stderr)
        finally:
            signal.signal(signal.SIGINT, old_handler)

    print(f"\n{'=' * 52}")
    print(f"Corregides              : {len(ok):>4}")
    print(f"Sense generar (VIES)    : {len(vies_ko):>4}   -> {_pendientes_vies_path()}")
    print(f"CRM ok, Almacén pendent : {len(almacen_pend):>4}")
    print(f"Errors                  : {len(fallos):>4}")
    print(f"Ja no calia             : {len(ya_hechas):>4}")
    for lista, titulo in ((vies_ko, "VIES no vàlid"), (almacen_pend, "Almacén a fer a mà")):
        if lista:
            print(f"\n{titulo}: {', '.join(lista)}")
    if fallos:
        print("\nErrors:")
        for c, m in fallos:
            print(f"  {c}: {m[:200]}")
    return 0 if not fallos and not almacen_pend else 1


# --- Rectificar ventes antigues (SIN_RECTIFICATIVA) ---------------------------------

def construir_plan_rectificar(p: dict, ventas: list[dict], anuladas: bool = False) -> list[dict]:
    """Ventes a rectificar. Per defecte: les ANTERIORS sense rectificativa d'una comanda en
    estat SIN_RECTIFICATIVA sol (la venda vigent ja quadra amb el CSV). Amb `anuladas`: la
    VIGENT d'una comanda anul·lada a RF en estat FALTA_RECT_ANULADA sol. En tots dos casos
    només es rectifica el que és net: sense transport/casc/descompte, peces d'1 unitat i
    amb suma de peces == total."""
    ev = evaluar(p, ventas)
    esperado = "FALTA_RECT_ANULADA" if anuladas else "SIN_RECTIFICATIVA"
    if ev["estado"] != esperado:
        raise CorreccionNoAplicable(
            f"estat {ev['estado']} (només {esperado} sol): {ev['detalle']}")
    pend = ([ventas[-1]] if anuladas
            else [v for v in ventas[:-1] if not v.get("es_devolucion")])
    for v in pend:
        piezas = v.get("piezas") or []
        if not piezas:
            raise CorreccionNoAplicable(f"la venda {v['id']} no té peces")
        for k in ("total_envio", "total_casco", "total_descuento"):
            if float(v.get(k) or 0) != 0:
                raise CorreccionNoAplicable(f"venda {v['id']}: {k}={v.get(k)} ≠ 0 (cal fer-ho a mà)")
        for pz in piezas:
            if int((pz.get("venta_relationship") or {}).get("unidades") or 1) != 1:
                raise CorreccionNoAplicable(f"venda {v['id']}: peça {pz.get('id')} amb més d'1 unitat")
        suma = sum(float(pz.get("precio_venta") or 0) for pz in piezas)
        if abs(suma - float(v["total"])) > 0.0101 * len(piezas):
            raise CorreccionNoAplicable(
                f"venda {v['id']}: la suma de peces ({suma:.2f}) no quadra amb el total ({v['total']})")
    return pend


def cmd_rectificar_ventas_rf(csv_path: str, codigos: list[str], informe_path: str | None,
                             dry_run: bool, anuladas: bool = False) -> int:
    """Genera la rectificativa de les ventes ANTERIORS d'aquestes comandes (la venda
    nova ja és correcta; només falta rectificar l'errònia). `cancelar_envio` sempre
    false (a true envia un correu al client)."""
    try:
        pedidos = leer_csv(Path(csv_path))
    except (OSError, StopIteration) as e:
        print(f"ERROR: no es pot llegir el CSV {csv_path}: {e}", file=sys.stderr)
        return 1

    sesion = vc.SesionVO()
    planes: list[tuple[str, list[dict], dict]] = []
    saltadas: list[tuple[str, str]] = []
    with httpx.Client(timeout=60.0) as cli:
        print(f"{len(codigos)} comandes; preparant els plans (només lectura)...")
        for cod in codigos:
            if cod not in pedidos:
                saltadas.append((cod, "no és al CSV"))
                continue
            try:
                ventas = ventas_rf_de_pedido(sesion, cli, cod)
                planes.append((cod, construir_plan_rectificar(pedidos[cod], ventas, anuladas), ventas[-1]))
            except CorreccionNoAplicable as e:
                saltadas.append((cod, str(e)))
            except vc.SinCredencialesVOError as e:
                print(f"\n⚠ {e}", file=sys.stderr)
                return 1
            except Exception as e:  # noqa: BLE001
                saltadas.append((cod, f"error consultant el CRM: {e}"))

        if saltadas:
            print(f"\nSaltades ({len(saltadas)}):")
            for cod, m in saltadas:
                print(f"  {cod}: {m[:150]}")
        if not planes:
            print("\nRes per rectificar.")
            return 0

        print(f"\nA RECTIFICAR ({len(planes)} comandes):")
        for cod, pend, vigente in planes:
            txt = ", ".join(f"{v['numero']} ({v['total']}, {len(v['piezas'])} peça/ces)" for v in pend)
            print(f"  {cod:<9} {txt}   | venda vigent {vigente['numero']} ({vigente['total']})")

        if dry_run:
            print("\n[--dry-run] No s'ha escrit res al CRM. Cos de la 1a rectificativa:")
            print(f"    {cuerpo_devolucion(planes[0][1][0], planes[0][1][0]['piezas'])}")
            return 0

        resp = input(f"\n¿Generar la rectificativa de {sum(len(p) for _, p, _ in planes)} venda(es) "
                     f"antiga(es) de {len(planes)} comanda(es)? Escriu SI per confirmar: ")
        if resp.strip().upper() != "SI":
            print("Cancel·lat, no s'ha escrit res.")
            return 1

        ok: list[str] = []
        fallos: list[tuple[str, str]] = []
        seguidos = 0
        try:
            for n, (cod, pend, _) in enumerate(planes, 1):
                print(f"\n[{n}/{len(planes)}] {cod}")
                try:
                    pend = construir_plan_rectificar(
                        pedidos[cod], ventas_rf_de_pedido(sesion, cli, cod), anuladas)
                    for v in pend:
                        dev = rf.crear_devolucion(sesion, cli, cuerpo_devolucion(v, v["piezas"]))
                        _log(cod, "rectificativa_antigua", venta=v["id"], devolucion=dev.get("id"))
                        print(f"  ✔ venda {v['numero']} rectificada (devolució {dev.get('id')})")
                    ev = evaluar(pedidos[cod], ventas_rf_de_pedido(sesion, cli, cod))
                    print(f"  resultat: {ev['estado']}")
                    if ev["estado"] != "OK":
                        raise CorreccionError(f"estat final {ev['estado']}: {ev['detalle']}")
                    ok.append(cod)
                    seguidos = 0
                    if informe_path:
                        marcar_en_informe(informe_path, cod, "RECTIFICADA")
                except CorreccionNoAplicable as e:
                    print(f"  s'omet: {e}")
                except (CorreccionError, rf.VOEscrituraError) as e:
                    _log(cod, "error", error=str(e))
                    print(f"  ERROR: {e}", file=sys.stderr)
                    fallos.append((cod, str(e)))
                    seguidos += 1
                    if seguidos >= MAX_FALLOS_SEGUIDOS:
                        print(f"\nPARADA: {MAX_FALLOS_SEGUIDOS} fallades seguides.", file=sys.stderr)
                        break
        except KeyboardInterrupt:
            print("\nInterromput per l'usuari; resum parcial:")

    print(f"\n{'=' * 52}")
    print(f"Rectificades : {len(ok):>3}")
    print(f"Errors       : {len(fallos):>3}")
    for c, m in fallos:
        print(f"  {c}: {m[:200]}")
    return 0 if not fallos else 1
