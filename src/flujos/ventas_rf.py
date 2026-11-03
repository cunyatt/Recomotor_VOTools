"""Lògica compartida de ventes RecambioFacil (RF, plataforma_id=3 al CRM):
lectura del CSV "pedidosrecibidos" i comparació amb les ventes de VO.

Només llegeix. Usat per `scripts/revisar_ventas_rf.py` (informe) i per
`corregir_ventas_rf.py` (correcció de DIF_IMPORTE).

Avisos de `evaluar` (tolerància màxima 1 cèntim):
  DIF_IMPORTE            "Total (sin IVA)" no coincideix amb total/subtotal de VO,
                         o "Importe RF pago" no coincideix amb total_iva de VO.
  IVA_0_POSIBLE          El CSV té Total sin IVA == Importe RF pago (client
                         intracomunitari, IVA 0%) però VO ha cobrat IVA.
  SIN_RECTIFICATIVA      Hi ha diverses ventes pel mateix codi (la errònia + la
                         correcta, més recent); una venda anterior no té
                         rectificativa (es_devolucion buit).
  FALTA_RECT_ANULADA     Pedido anulat a RF però la venda vigent no té rectificativa.
  FALTA_RECT_DEVOLUCION  El CSV té "Cod. Devolucion" però la venda vigent no té
                         rectificativa.
  NO_EN_CRM              Comanda del CSV sense venda RF al CRM (revisió manual).
  ERROR_CRM              Error de xarxa/CRM després de 3 intents.
Sense avisos = "OK". Venda vigent = la de id més alt per codigo_pedido.
Rectificativa feta = es_devolucion no buit (patró confirmat en 40 casos reals).
"""
from __future__ import annotations

import csv
import re
import time
from pathlib import Path

import httpx

import src.crm.vo_client as vc

RF_PLATAFORMA_ID = 3
TOL = 0.0101  # màxim 1 cèntim de diferència (marge per a floats)


def num(s: str) -> float | None:
    s = (s or "").strip()
    if "," in s:
        s = s.replace(".", "").replace(",", ".")
    try:
        return float(s)
    except ValueError:
        return None


def igual(a: float, b: float) -> bool:
    return abs(a - b) <= TOL


def leer_csv(path: Path) -> dict[str, dict]:
    """Un registre per codi de comanda. Files repetides (diverses línies /
    reenviaments): Total sense IVA = màxim, Importe RF pago = primer ≠ 0
    (tots dos són de la comanda sencera, repetits a cada fila)."""
    with open(path, encoding="cp1252", newline="") as f:
        rows = list(csv.DictReader(f, delimiter=";"))
    cols = list(rows[0])
    c_cod = next(k for k in cols if k.endswith("digo pedido"))
    c_tot = next(k for k in cols if k.startswith("Total (sin"))
    c_pago = next(k for k in cols if k.startswith("Importe RF"))
    c_anul = next(k for k in cols if k.startswith("Pedido anulado"))
    c_dev = next(k for k in cols if k.startswith("Cod. Devol"))
    c_vat = next((k for k in cols if k == "VAT"), None)
    c_den = next((k for k in cols if k.startswith("Denominaci")), None)
    c_uni = next((k for k in cols if k.startswith("Precio unidad")), None)
    pedidos: dict[str, dict] = {}
    for r in rows:
        cod = r[c_cod].strip()
        p = pedidos.setdefault(cod, {"codigo": cod, "total": 0.0, "pago": 0.0,
                                     "anulado": False, "devolucion": False,
                                     "fecha": r["Fecha"],
                                     "vat": r[c_vat].strip() if c_vat else "",
                                     "lineas": {}, "lineas_conflicto": False})
        # "Denominación" = "<id_referencia_plataforma> - <nom>"; el preu unitari és
        # de cada peça. Files repetides (reenviaments) = mateix id i mateix preu.
        m = re.match(r"\s*(\d+)\s*-", r[c_den]) if c_den and c_uni else None
        if m:
            precio = num(r[c_uni])
            if p["lineas"].setdefault(m.group(1), precio) != precio:
                p["lineas_conflicto"] = True
        p["total"] = max(p["total"], num(r[c_tot]) or 0.0)
        pago = num(r[c_pago]) or 0.0
        if not p["pago"] and pago:
            p["pago"] = pago
        p["anulado"] |= r[c_anul].strip().upper() == "SI"
        p["devolucion"] |= bool(r[c_dev].strip())
    return pedidos


def ventas_rf_de_pedido(sesion: vc.SesionVO, cli: httpx.Client, codigo: str) -> list[dict]:
    """Ventes RF amb aquest codigo_pedido, ordenades per id (l'última és la
    vigent). 3 intents; propaga l'última excepció."""
    for intento in range(3):
        try:
            ventas = vc.lista_desde_respuesta(
                vc.buscar_ventas_por_pedido(sesion, cli, codigo))
            break
        except Exception:  # noqa: BLE001
            if intento == 2:
                raise
            time.sleep(2 * (intento + 1))
    ventas = [v for v in ventas
              if str(v.get("codigo_pedido") or "").strip() == codigo
              and (v.get("plataforma") or {}).get("id", v.get("plataforma_id"))
              == RF_PLATAFORMA_ID]
    ventas.sort(key=lambda x: x["id"])
    return ventas


def evaluar(p: dict, ventas: list[dict]) -> dict:
    """Compara una comanda del CSV amb les seves ventes (ordenades per id)."""
    out = {**p, "estado": "", "vo_id": "", "vo_numero": "", "vo_total": "",
           "vo_subtotal": "", "vo_total_iva": "", "detalle": ""}
    if not ventas:
        out["estado"] = "NO_EN_CRM"
        return out

    v = ventas[-1]  # vigent
    tot, sub, iva = (float(v.get(k) or 0) for k in ("total", "subtotal", "total_iva"))
    out.update(vo_id=v["id"], vo_numero=v.get("numero", ""), vo_total=tot,
               vo_subtotal=sub, vo_total_iva=iva, rectificada=bool(v.get("es_devolucion")))

    avisos: list[str] = []
    det: list[str] = []

    sin_iva_ok = igual(p["total"], tot) or igual(p["total"], sub)
    con_iva_ok = bool(p["pago"]) and igual(p["pago"], iva)
    if not sin_iva_ok and not con_iva_ok:
        avisos.append("DIF_IMPORTE")
        det.append(f"sin IVA CSV={p['total']:.2f} VO total={tot:.2f}/subtotal={sub:.2f}")
    elif not sin_iva_ok:
        # L'import amb IVA (el que RF paga) quadra: només canvia el tipus d'IVA (p. ex.
        # client portuguès sense VIES vàlid, que paga el 23%). No és un error.
        det.append(f"sin IVA VO={tot:.2f} (CSV {p['total']:.2f}) però l'import amb IVA "
                   f"quadra ({iva:.2f}): IVA del client diferent")

    if p["pago"]:
        if igual(p["total"], p["pago"]) and not igual(iva, tot):
            avisos.append("IVA_0_POSIBLE")
            det.append(f"CSV sense IVA (pago={p['pago']:.2f}) però VO cobra IVA "
                       f"(total={tot:.2f}, con IVA={iva:.2f}) vat={p['vat']}")
        elif not igual(p["pago"], iva):
            if "DIF_IMPORTE" not in avisos:
                avisos.append("DIF_IMPORTE")
            det.append(f"con IVA CSV={p['pago']:.2f} VO={iva:.2f}")

    sin_rect = [x for x in ventas[:-1] if not x.get("es_devolucion")]
    if sin_rect:
        avisos.append("SIN_RECTIFICATIVA")
        det.append("venda(es) anterior(s) sense rectificativa: "
                   + ",".join(f"{x['id']}({x.get('numero', '')})" for x in sin_rect))

    if not v.get("es_devolucion"):
        if p["anulado"]:
            avisos.append("FALTA_RECT_ANULADA")
            det.append("anulada a RF, sense rectificativa a la venda vigent")
        elif p["devolucion"]:
            avisos.append("FALTA_RECT_DEVOLUCION")
            det.append("amb devolució al CSV, sense rectificativa a la venda vigent")

    out["estado"] = "+".join(avisos) if avisos else "OK"
    out["detalle"] = " | ".join(det)
    return out


def revisar(sesion: vc.SesionVO, cli: httpx.Client, p: dict) -> dict:
    try:
        ventas = ventas_rf_de_pedido(sesion, cli, p["codigo"])
    except Exception as e:  # noqa: BLE001
        return {**p, "estado": "ERROR_CRM", "detalle": str(e)[:200], "vo_id": "",
                "vo_numero": "", "vo_total": "", "vo_subtotal": "", "vo_total_iva": ""}
    return evaluar(p, ventas)
