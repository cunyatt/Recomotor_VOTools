"""CLI: sube a Opisto la factura (ya generada en VentaOnline) de un
pedido concreto. Orquesta vo_client.py + opisto_client.py — ver
NOTAS_FLUJO_OPISTO.md para el flujo completo y qué está confirmado.

Uso:

    python subir_facturas.py inspeccionar-vo 32050959
        Solo LECTURA: busca el pedido en VO y vuelca el JSON crudo de
        /ventas (y, si encuentra un id de factura reconocible,
        también el de /facturas/generate_pdf). Úsalo PRIMERO, antes de
        "subir", para confirmar la forma real de la respuesta — el
        código de extracción (vo_client.py) prueba varias claves
        plausibles pero no está confirmado con datos reales todavía.

    python subir_facturas.py subir 32050959 --dry-run
        Hace TODO el flujo de lectura (VO + Opisto) y construye el XML
        de AlterCommande, pero lo IMPRIME en vez de mandarlo. Para
        revisar antes de la primera prueba real.

    python subir_facturas.py subir 32050959
        Flujo completo real. Pide confirmación explícita (escribir "SI")
        antes de tocar nada en Opisto. `--casse-id` por defecto usa el
        de las credenciales (normalmente 6245).

No hace lotes ni bucles sobre "todas las pendientes" todavía —
deliberado: primero hay que validar el flujo completo contra UN pedido
real (ver NOTAS_FLUJO_OPISTO.md, sin sandbox de Opisto cualquier prueba
es contra producción).
"""

from __future__ import annotations

import argparse
import sys

from src.flujos.subir_factura import (
    cmd_inspeccionar_vo,
    cmd_listar,
    cmd_subir,
    cmd_subir_todas,
)
from src.flujos.marcar_enviado import (
    cmd_listar_por_enviar,
    cmd_marcar_enviado,
    cmd_marcar_enviado_ecooparts,
    cmd_marcar_enviado_ricambipro,
    cmd_procesar_pendientes_ecooparts,
    cmd_procesar_pendientes_ricambipro,
)
from src.flujos.subir_factura_ecooparts import (
    cmd_procesar_facturas_ecooparts,
    cmd_subir_factura_ecooparts,
)
from src.flujos.marcar_enviado_francecasse import (
    cmd_marcar_enviado_francecasse,
    cmd_procesar_pendientes_francecasse,
)
from src.flujos.corregir_ventas_rf import (
    cmd_corregir_ventas_rf,
    cmd_corregir_ventas_rf_lote,
    cmd_rectificar_ventas_rf,
)
from src.flujos.marcar_enviado_pro import (
    cmd_procesar_pendientes_pro,
    cmd_ver_pendientes_pro,
)
from src.flujos.reembolsos_ovoko import (
    cmd_procesar_reembolsos_ovoko,
    cmd_ver_reembolsos_ovoko,
)

# Evita el mojibake visto en consola con nombres/direcciones con tildes
# (p. ej. "Vinaròs" -> "Vinar?s") — la consola de Windows no siempre usa
# UTF-8 por defecto aunque los datos en sí ya vienen correctos.
if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    except (AttributeError, ValueError):
        pass


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="comando", required=True)

    p_listar = sub.add_parser("listar", help="Lista los pedidos pendientes de factura en Opisto")
    p_listar.add_argument("--casse-id", default=None)

    p_listar_enviar = sub.add_parser(
        "listar-por-enviar",
        help="Escanea los pedidos con transportista cargado pero sin marcar como enviado")
    p_listar_enviar.add_argument("--casse-id", default=None)
    p_listar_enviar.add_argument("--limite", type=int, default=None,
                                  help="Máximo de pedidos a comprobar en detalle (por defecto, todos)")

    p_inspeccionar = sub.add_parser("inspeccionar-vo", help="Vuelca el JSON real de VO (solo lectura)")
    p_inspeccionar.add_argument("pedido")

    p_subir = sub.add_parser("subir", help="Sube la factura de un pedido a Opisto")
    p_subir.add_argument("pedido")
    p_subir.add_argument("--casse-id", default=None)
    p_subir.add_argument("--dry-run", action="store_true",
                          help="Construye todo pero no manda AlterCommande/AddCommandeInvoice")

    p_subir_todas = sub.add_parser(
        "subir-todas", help="Sube la factura de TODOS los pedidos pendientes, uno a uno")
    p_subir_todas.add_argument("--casse-id", default=None)
    p_subir_todas.add_argument("--limite", type=int, default=None,
                               help="Máximo de pedidos a procesar (por defecto, todos)")

    p_enviado = sub.add_parser("marcar-enviado",
                               help="Marca un pedido como enviado y notifica al cliente")
    p_enviado.add_argument("pedido")
    p_enviado.add_argument("--casse-id", default=None)
    p_enviado.add_argument("--dry-run", action="store_true",
                           help="Construye todo pero no manda el email ni el AlterCommande")

    p_ecooparts = sub.add_parser(
        "marcar-enviado-ecooparts",
        help="Marca un pedido como enviado en Ecooparts (por código EP)")
    p_ecooparts.add_argument("pedido",
                              help="Codi EP del pedido (p.ex. EP14320423505)")
    p_ecooparts.add_argument("--dry-run", action="store_true",
                              help="Construeix tot però no envia res a Ecooparts")

    p_pendents = sub.add_parser(
        "procesar-pendientes-ecooparts",
        help="Classifica i processa en bloc tots els pedidos en estat Pagado a Ecooparts")
    p_pendents.add_argument("--dry-run", action="store_true",
                             help="Classifica i mostra el que faria, sense escriure res")

    p_fac_ec = sub.add_parser(
        "subir-factura-ecooparts",
        help="Puja a Ecooparts la factura d'UN pedido (per codi EP)")
    p_fac_ec.add_argument("pedido", help="Codi EP del pedido (p.ex. EP9681460939)")
    p_fac_ec.add_argument("--dry-run", action="store_true",
                          help="Construeix tot però no puja res a Ecooparts")

    p_fac_ec_tots = sub.add_parser(
        "procesar-facturas-ecooparts",
        help="Puja les factures dels pedidos Enviado d'Ecooparts que no en tenen")
    p_fac_ec_tots.add_argument("--limite", type=int, default=None,
                               help="Pedidos Enviado (els més recents) a revisar "
                                    "(per defecte 100; 0 = tots)")
    p_fac_ec_tots.add_argument("--dry-run", action="store_true",
                               help="Classifica i mostra el que faria, sense escriure res")

    p_rp = sub.add_parser(
        "marcar-enviado-ricambipro",
        help="Marca un pedido com a enviat a RicambiPro (per número de pedido)")
    p_rp.add_argument("pedido", help="Número de pedido RicambiPro (p.ex. 526374)")
    p_rp.add_argument("--dry-run", action="store_true",
                      help="Construeix tot però no envia res a RicambiPro")

    p_rp_tots = sub.add_parser(
        "procesar-pendientes-ricambipro",
        help="Classifica i processa en bloc tots els pedidos pendents a RicambiPro")
    p_rp_tots.add_argument("--dry-run", action="store_true",
                            help="Classifica i mostra el que faria, sense escriure res")

    p_fc = sub.add_parser(
        "marcar-enviado-francecasse",
        help="Marca una comanda com a enviada a FranceCasse (per id_order)")
    p_fc.add_argument("pedido",
                      help="id_order de FranceCasse (N de la URL del detall, p.ex. 49572)")
    p_fc.add_argument("--dry-run", action="store_true",
                      help="Construeix tot però no envia res a FranceCasse")

    p_fc_tots = sub.add_parser(
        "procesar-pendientes-francecasse",
        help="Classifica i processa en bloc totes les comandes pendents a FranceCasse")
    p_fc_tots.add_argument("--dry-run", action="store_true",
                            help="Classifica i mostra el que faria, sense escriure res")

    p_rf = sub.add_parser(
        "corregir-ventas-rf",
        help="Corregeix una venda RecambioFacil amb DIF_IMPORTE (duplica pressupost, "
             "preu del CSV, venda nova i rectificativa de l'errònia)")
    p_rf.add_argument("pedido", help="Codi de comanda RF (columna 'Código pedido' del CSV)")
    p_rf.add_argument("--csv", required=True,
                      help="CSV 'pedidosrecibidos' de RecambioFacil")
    p_rf.add_argument("--dry-run", action="store_true",
                      help="Mostra el pla i el que faria, sense escriure res al CRM")
    p_rf.add_argument("--espanyol-sense-vies", action="store_true",
                      help="Omet el VIES si el client és espanyol i el pressupost té IVA")

    p_rf_lote = sub.add_parser(
        "corregir-ventas-rf-lote",
        help="Corregeix en bloc les ventes RecambioFacil amb DIF_IMPORTE d'una peça "
             "(una sola confirmació; si una falla o el VIES no valida, continua)")
    p_rf_lote.add_argument("--csv", required=True,
                           help="CSV 'pedidosrecibidos' de RecambioFacil")
    p_rf_lote.add_argument("--informe", default=None,
                           help="Informe de scripts/revisar_ventas_rf.py: només es miren "
                                "les seves files DIF_IMPORTE (si no, es miren totes)")
    p_rf_lote.add_argument("--limit", type=int, default=None,
                           help="Màxim de comandes a corregir en aquesta execució")
    p_rf_lote.add_argument("--espanyols-sense-vies", action="store_true",
                           help="Mode alternatiu: només les comandes que van quedar VIES_NO_VALIDO "
                                "a l'informe amb client espanyol i IVA; es corregeixen sense VIES. "
                                "Requereix --informe")

    p_rect = sub.add_parser(
        "rectificar-ventas-rf",
        help="Genera la rectificativa de la venda ANTIGA d'unes comandes RecambioFacil "
             "(estat SIN_RECTIFICATIVA: la venda nova ja és correcta)")
    p_rect.add_argument("codigos", nargs="+", help="Codis de comanda RF (columna 'Código pedido')")
    p_rect.add_argument("--csv", required=True, help="CSV 'pedidosrecibidos' de RecambioFacil")
    p_rect.add_argument("--informe", default=None,
                        help="Informe on apuntar RECTIFICADA a `correccion` (opcional)")
    p_rect.add_argument("--dry-run", action="store_true",
                        help="Mostra el pla i el cos, sense escriure res al CRM")
    p_rect.add_argument("--anulades", action="store_true",
                        help="Mode per a comandes anul·lades a RF (estat FALTA_RECT_ANULADA): "
                             "rectifica la venda VIGENT en lloc de l'antiga")

    sub.add_parser(
        "ver-pendientes-pro",
        help="Llista i classifica els pedidos pendents d'embalado a PRO (Neryus/UWP)")

    p_pro_tots = sub.add_parser(
        "procesar-pendientes-pro",
        help="Classifica i processa en bloc tots els pedidos pendents a PRO (Neryus/UWP)")
    p_pro_tots.add_argument("--dry-run", action="store_true",
                             help="Classifica i mostra el que faria, sense escriure res")

    sub.add_parser(
        "ver-reembolsos-ovoko",
        help="Llista i classifica les devolucions pendents de factura a Ovoko")

    p_ovoko_tots = sub.add_parser(
        "procesar-reembolsos-ovoko",
        help="Puja les factures de reemborsament (credit invoices) pendents a Ovoko")
    p_ovoko_tots.add_argument("--dry-run", action="store_true",
                               help="Classifica i mostra el que faria, sense escriure res")

    args = parser.parse_args()
    if args.comando == "listar":
        return cmd_listar(args.casse_id)
    if args.comando == "listar-por-enviar":
        return cmd_listar_por_enviar(args.casse_id, args.limite)
    if args.comando == "marcar-enviado":
        return cmd_marcar_enviado(args.pedido, args.casse_id, args.dry_run)
    if args.comando == "inspeccionar-vo":
        return cmd_inspeccionar_vo(args.pedido)
    if args.comando == "subir":
        return cmd_subir(args.pedido, args.casse_id, args.dry_run)
    if args.comando == "subir-todas":
        return cmd_subir_todas(args.casse_id, args.limite)
    if args.comando == "marcar-enviado-ecooparts":
        return cmd_marcar_enviado_ecooparts(args.pedido, args.dry_run)
    if args.comando == "procesar-pendientes-ecooparts":
        return cmd_procesar_pendientes_ecooparts(args.dry_run)
    if args.comando == "subir-factura-ecooparts":
        return cmd_subir_factura_ecooparts(args.pedido, args.dry_run)
    if args.comando == "procesar-facturas-ecooparts":
        return cmd_procesar_facturas_ecooparts(args.limite, args.dry_run)
    if args.comando == "marcar-enviado-ricambipro":
        return cmd_marcar_enviado_ricambipro(args.pedido, args.dry_run)
    if args.comando == "procesar-pendientes-ricambipro":
        return cmd_procesar_pendientes_ricambipro(args.dry_run)
    if args.comando == "marcar-enviado-francecasse":
        return cmd_marcar_enviado_francecasse(args.pedido, args.dry_run)
    if args.comando == "procesar-pendientes-francecasse":
        return cmd_procesar_pendientes_francecasse(args.dry_run)
    if args.comando == "corregir-ventas-rf":
        return cmd_corregir_ventas_rf(args.pedido, args.csv, args.dry_run, args.espanyol_sense_vies)
    if args.comando == "corregir-ventas-rf-lote":
        return cmd_corregir_ventas_rf_lote(args.csv, args.informe, args.limit,
                                           args.espanyols_sense_vies)
    if args.comando == "rectificar-ventas-rf":
        return cmd_rectificar_ventas_rf(args.csv, args.codigos, args.informe, args.dry_run,
                                        args.anulades)
    if args.comando == "ver-pendientes-pro":
        return cmd_ver_pendientes_pro()
    if args.comando == "procesar-pendientes-pro":
        return cmd_procesar_pendientes_pro(args.dry_run)
    if args.comando == "ver-reembolsos-ovoko":
        return cmd_ver_reembolsos_ovoko()
    if args.comando == "procesar-reembolsos-ovoko":
        return cmd_procesar_reembolsos_ovoko(args.dry_run)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
