"""Script TEMPORAL: puja les factures de reemborsament (is_credit_invoice=1) dels
53 pedidos CANCEL·LATS d'Ovoko que, al backoffice (Pedidos -> Cancelado ->
detall -> Devolución -> Reembolso), mostren el botó "Subir la factura de abono"
(és a dir, sense factura de crèdit pujada). Els altres 37 cancel·lats ja tenen
la factura (DVO-...) i NO hi són. Llista confirmada 02/10/2026 escanejant els
90 pedidos cancel·lats (cada un amb una sola devolució).

Aquests pedidos NO surten a l'API pública get/order_returns, per això es fa amb
la llista d'order_id copiada del backoffice, igual que el lot de les 54.

Ús:
    python procesar_cancelados_ovoko_manual.py --primera   # puja NOMÉS 1 i para
    python procesar_cancelados_ovoko_manual.py             # puja tots els candidats

--primera és per comprovar al backoffice que la factura queda pujada (botó amb
"DVO-...") abans de pujar-ne més: pedido cancel·lat + importInvoice no s'havia
provat mai.

Esborrar aquest fitxer un cop processats.
"""
import sys

import httpx

import src.crm.vo_client as vc
import src.marketplaces.ovoko.client as ovoko
from src.flujos.reembolsos_ovoko import (
    _clasificar_tots, _mostrar_clasificacio, _descargar_pdf_devolucion,
)

# order_id dels 53 pedidos cancel·lats sense factura de crèdit (02/10/2026).
ORDER_IDS: list[str] = """
7809168 7838931 7840051 7840865 7847807 7853407 7859953 7876254 7876567 7887431
7890656 7902299 7903598 7903747 7911437 7915278 7923844 7925630 7938015 7954100
7989713 8036253 8044144 8045733 8046987 8054813 8066908 8071096 8110912 8253611
8277761 8298720 8318431 8384658 8403095 8413327 8415497 8417129 8423079 8446894
8453541 8498404 8523671 8535390 8542195 9195608 9250105 9262270 9324166 9442963
9465713 9506520 9660400
""".split()
assert len(ORDER_IDS) == len(set(ORDER_IDS)) == 53


def main() -> int:
    nomes_primera = "--primera" in sys.argv[1:]
    print(f"{len(ORDER_IDS)} order_id carregats."
          + ("  [--primera: només se'n pujarà 1]" if nomes_primera else ""))
    sesion_vo = vc.SesionVO()
    # return_id només serveix per al registre; el flux només usa order_id.
    devoluciones = [ovoko.DevolucionOvoko(return_id="?", order_id=oid)
                    for oid in ORDER_IDS]

    with httpx.Client(timeout=60.0) as cli_vo, ovoko.make_client() as cli_ovoko:
        print("Classificant (consulta VentaOnline)...")
        clasifs = _clasificar_tots(sesion_vo, cli_vo, devoluciones)
        _mostrar_clasificacio(clasifs)

        a_pujar = [c for c in clasifs if c.mode == "a_pujar"]
        if not a_pujar:
            print("\nRes a processar.")
            return 0
        if nomes_primera:
            a_pujar = a_pujar[:1]

        resp = input(f"\n¿Pujar {len(a_pujar)} factura(es) de reemborsament a Ovoko "
                     "(is_credit_invoice=1)? Escriu SI per confirmar: ")
        if resp.strip().upper() != "SI":
            print("Cancel·lat, no s'ha escrit res.")
            return 1

        ok: list[str] = []
        fallos: list[str] = []
        for c in a_pujar:
            try:
                pdf_bytes = _descargar_pdf_devolucion(sesion_vo, cli_vo, c.factura_id)
                ovoko.importar_factura(cli_ovoko, c.order_id, c.invoice_number, pdf_bytes)
                ok.append(f"{c.order_id}/{c.invoice_number}")
                print(f"  ✓ {c.order_id}/{c.invoice_number}")
            except Exception as e:  # noqa: BLE001
                fallos.append(f"{c.order_id}/{c.invoice_number}: {e}")
                print(f"  ⚠ ERROR {c.order_id}/{c.invoice_number}: {e}", file=sys.stderr)

        print(f"\n{len(ok)} pujades correctament, {len(fallos)} fallides.")
        if nomes_primera and ok:
            print(f"Comprova al backoffice (pedido {ok[0].split('/')[0]} -> Devolución -> "
                  "Reembolso) que el botó mostra el número de factura. Si és correcte, "
                  "executa'l sense --primera.")
    return 0 if not fallos else 1


if __name__ == "__main__":
    raise SystemExit(main())
