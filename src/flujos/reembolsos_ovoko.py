"""Flux: pujar factures de reemborsament (credit invoices) a Ovoko.

Automàtic, per a cada devolució d'Ovoko amb status=="Returned" I com a
mínim un refund amb invoice IS NULL (ovoko.listar_devoluciones_pendientes
ja descarta a l'origen els que tenen tots els refunds facturats — mai
arriben aquí ni cal consultar VO per ells):
  1. Ovoko: llista devolucions pendents (order_id, return_id).
  2. VO: cerca venda per order_id → numero_presupuesto.
  3. VO: obtener_devoluciones(numero_presupuesto) → cada Devolucion
     trobada (DVO/CVO) és una factura de crèdit separada a pujar.
  4. Descarrega el PDF de VO (generate_pdf/{factura_id}).
  5. Ovoko: POST /crm/importInvoice amb is_credit_invoice=1.

Sense cap estat local: Ovoko ja exposa el senyal real de "ja té factura"
(refunds[].invoice no nul) — no cal guardar res en disc, sempre es pot
tornar a preguntar a l'API.
"""

from __future__ import annotations

import sys
from dataclasses import dataclass

import httpx

import src.crm.vo_client as vc
import src.marketplaces.ovoko.client as ovoko


# --- Classificació ------------------------------------------------------

@dataclass
class _ClasifOvoko:
    order_id: str
    return_id: str
    numero_presupuesto: str = ""
    invoice_number: str = ""
    factura_id: str = ""
    mode: str = ""  # "a_pujar" | "avisar" | "fallo"
    aviso: str = ""
    error: str = ""


def _decidir_order(sesion_vo: vc.SesionVO, cli_vo: httpx.Client,
                    dev_ovoko: ovoko.DevolucionOvoko) -> list[_ClasifOvoko]:
    base = {"order_id": dev_ovoko.order_id, "return_id": dev_ovoko.return_id}

    try:
        data_vo = vc.buscar_ventas_por_pedido(sesion_vo, cli_vo, dev_ovoko.order_id)
        ventas = vc.lista_desde_respuesta(data_vo)
    except Exception as e:  # noqa: BLE001
        return [_ClasifOvoko(**base, mode="fallo", error=f"VO: {e}")]
    if not ventas:
        return [_ClasifOvoko(**base, mode="avisar", aviso="no trobada venda a VO")]

    venta = ventas[0]
    numero_pvo = str((venta.get("presupuesto") or {}).get("numero") or "").strip()
    if not numero_pvo:
        return [_ClasifOvoko(**base, mode="avisar", aviso="venda sense numero_presupuesto")]

    try:
        devoluciones_vo = vc.obtener_devoluciones(sesion_vo, cli_vo, numero_pvo)
    except Exception as e:  # noqa: BLE001
        return [_ClasifOvoko(**base, numero_presupuesto=numero_pvo, mode="fallo",
                             error=f"VO devoluciones: {e}")]
    if not devoluciones_vo:
        return [_ClasifOvoko(**base, numero_presupuesto=numero_pvo, mode="avisar",
                             aviso="sense devolucions a VO per aquest numero_presupuesto")]

    resultat: list[_ClasifOvoko] = []
    for d in devoluciones_vo:
        extra = {**base, "numero_presupuesto": numero_pvo, "invoice_number": d.numero}
        if not d.factura_id:
            resultat.append(_ClasifOvoko(**extra, mode="avisar",
                                         aviso="devolució sense factura_id a VO"))
            continue
        resultat.append(_ClasifOvoko(**extra, factura_id=d.factura_id, mode="a_pujar"))
    return resultat


def _clasificar_tots(sesion_vo: vc.SesionVO, cli_vo: httpx.Client,
                     devoluciones_ovoko: list[ovoko.DevolucionOvoko]) -> list[_ClasifOvoko]:
    resultat: list[_ClasifOvoko] = []
    for i, dev in enumerate(devoluciones_ovoko, 1):
        print(f"  [{i}/{len(devoluciones_ovoko)}] order {dev.order_id}...", end="\r")
        try:
            resultat.extend(_decidir_order(sesion_vo, cli_vo, dev))
        except Exception as e:  # noqa: BLE001
            resultat.append(_ClasifOvoko(order_id=dev.order_id, return_id=dev.return_id,
                                         mode="fallo", error=str(e)))
    print(" " * 60, end="\r")
    return resultat


def _mostrar_clasificacio(clasifs: list[_ClasifOvoko]) -> None:
    a_pujar = [c for c in clasifs if c.mode == "a_pujar"]
    a_avisar = [c for c in clasifs if c.mode == "avisar"]
    fallos = [c for c in clasifs if c.mode == "fallo"]

    if a_pujar:
        print(f"\nA PUJAR ({len(a_pujar)}):")
        for c in a_pujar:
            print(f"  order {c.order_id:<12} {c.invoice_number}  (PVO {c.numero_presupuesto})")

    if a_avisar:
        print(f"\nREVISAR MANUALMENT ({len(a_avisar)}):")
        for c in a_avisar:
            print(f"  order {c.order_id:<12} {c.aviso}")

    if fallos:
        print(f"\nFALLOS EN CLASSIFICACIÓ ({len(fallos)}):", file=sys.stderr)
        for c in fallos:
            print(f"  order {c.order_id:<12} {c.error}", file=sys.stderr)


def _descargar_pdf_devolucion(sesion_vo: vc.SesionVO, cli_vo: httpx.Client,
                              factura_id: str) -> bytes:
    respuesta = vc.generar_pdf_factura(sesion_vo, cli_vo, factura_id)
    url_pdf = vc.extraer_url_pdf(respuesta)
    return vc.descargar_pdf(url_pdf)


# --- Comandes -------------------------------------------------------------

def cmd_ver_reembolsos_ovoko() -> int:
    """Només lectura: llista i classifica les devolucions d'Ovoko."""
    sesion_vo = vc.SesionVO()

    with httpx.Client(timeout=60.0) as cli_vo, ovoko.make_client() as cli_ovoko:
        print("Obtenint devolucions pendents de factura a Ovoko...")
        try:
            devoluciones_ovoko = ovoko.listar_devoluciones_pendientes(cli_ovoko)
        except ovoko.SinCredencialesOvokoError as e:
            print(f"\n⚠ {e}")
            return 1
        except ovoko.OvokoError as e:
            print(f"ERROR: {e}", file=sys.stderr)
            return 1

        if not devoluciones_ovoko:
            print("Cap devolució pendent de factura a Ovoko.")
            return 0
        print(f"  {len(devoluciones_ovoko)} devolució(ns) trobada(es).")

        print("Classificant (consulta VentaOnline)...")
        clasifs = _clasificar_tots(sesion_vo, cli_vo, devoluciones_ovoko)

    _mostrar_clasificacio(clasifs)
    return 0


def cmd_procesar_reembolsos_ovoko(dry_run: bool) -> int:
    sesion_vo = vc.SesionVO()

    with httpx.Client(timeout=60.0) as cli_vo, ovoko.make_client() as cli_ovoko:
        print("Obtenint devolucions pendents de factura a Ovoko...")
        try:
            devoluciones_ovoko = ovoko.listar_devoluciones_pendientes(cli_ovoko)
        except ovoko.SinCredencialesOvokoError as e:
            print(f"\n⚠ {e}")
            return 1
        except ovoko.OvokoError as e:
            print(f"ERROR: {e}", file=sys.stderr)
            return 1

        if not devoluciones_ovoko:
            print("Cap devolució pendent de factura a Ovoko.")
            return 0
        print(f"  {len(devoluciones_ovoko)} devolució(ns) trobada(es).")

        print("Classificant (consulta VentaOnline)...")
        clasifs = _clasificar_tots(sesion_vo, cli_vo, devoluciones_ovoko)
        _mostrar_clasificacio(clasifs)

        a_pujar = [c for c in clasifs if c.mode == "a_pujar"]
        if not a_pujar:
            print("\nRes a processar.")
            return 0

        if dry_run:
            print("\n--- DRY-RUN ---")
            for c in a_pujar:
                try:
                    pdf_bytes = _descargar_pdf_devolucion(sesion_vo, cli_vo, c.factura_id)
                except Exception as e:  # noqa: BLE001
                    print(f"  ⚠ {c.order_id}/{c.invoice_number}: error descarregant PDF: {e}")
                    continue
                ovoko.importar_factura(cli_ovoko, c.order_id, c.invoice_number,
                                       pdf_bytes, dry_run=True)
            return 0

        resp = input(f"\n¿Pujar {len(a_pujar)} factura(es) de reemborsament a Ovoko "
                     "(is_credit_invoice=1)? Escriu SI per confirmar: ")
        if resp.strip().upper() != "SI":
            print("Cancel·lat, no s'ha escrit res.")
            return 1

        ok: list[str] = []
        fallos: list[str] = []
        for c in a_pujar:
            etiqueta = f"{c.order_id}/{c.invoice_number}"
            try:
                pdf_bytes = _descargar_pdf_devolucion(sesion_vo, cli_vo, c.factura_id)
                ovoko.importar_factura(cli_ovoko, c.order_id, c.invoice_number, pdf_bytes)
                print(f"  ✔ {etiqueta} pujada")
                ok.append(etiqueta)
            except Exception as e:  # noqa: BLE001
                print(f"  ⚠ ERROR {etiqueta}: {e}", file=sys.stderr)
                fallos.append(etiqueta)

    print(f"\n{'=' * 52}")
    print(f"Reemborsaments Ovoko: {len(ok):>3} ok  {len(fallos):>3} fallos")
    return 0 if not fallos else 1
