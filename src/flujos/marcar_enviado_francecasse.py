"""Flux "marcar enviado" per a FranceCasse (portal venedor, només web).

Creua amb VentaOnline per `id_order` (= `codigo_pedido` de la venda, amb
plataforma_id=25), n'agafa transportista + tracking i els carrega a FranceCasse
amb un sol POST (carrier_name + tracking_number), que també passa l'estat a
"Expédié". Mateix patró que RicambiPro: classifica, mostra, un "SI" de
confirmació, `--dry-run`, log d'auditoria JSONL.
"""
from __future__ import annotations

import sys
from dataclasses import dataclass

import httpx

import src.crm.vo_client as vc
import recomotor_conectors.marketplaces.francecasse.client as fc
from src.flujos.marcar_enviado import _almacen_estado_txt, _audit_log


@dataclass
class _ClasifFC:
    id_order: int
    referencia: str = ""
    carrier_name: str = ""
    tracking: str = ""
    transportista_id: int | None = None
    aviso: str = ""
    error: str = ""

    @property
    def mode(self) -> str:
        if self.error:
            return "fallo"
        if self.aviso:
            return "avisar"
        return "ok"


def _clasificar_en_vo(sesion_vo: vc.SesionVO, cli_vo: httpx.Client,
                      id_order: int, referencia: str = "") -> _ClasifFC:
    """Busca la venda a VO per `codigo_pedido` exacte (el `search` de VO també
    retorna coincidències parcials: id intern, id de peça, CIF...) i en treu
    transportista + tracking. Mai escriu res."""
    c = _ClasifFC(id_order=id_order, referencia=referencia)
    try:
        ventas = vc.lista_desde_respuesta(
            vc.buscar_ventas_por_pedido(sesion_vo, cli_vo, str(id_order)))
    except vc.SinCredencialesVOError:
        raise
    except Exception as e:  # noqa: BLE001
        c.error = f"CRM error: {e}"
        return c

    ventas = [v for v in ventas
              if str(v.get("codigo_pedido") or "").strip() == str(id_order)
              and v.get("plataforma_id") == fc.VO_PLATAFORMA_ID]
    if not ventas:
        c.aviso = "no trobada al CRM (codigo_pedido + plataforma France Casse)"
        return c
    if len(ventas) > 1:
        c.aviso = f"{len(ventas)} ventes al CRM per a aquest pedido — revisar"
        return c
    if vc.es_venta_cancelada(ventas[0]):
        c.aviso = "venda amb devolució al CRM"
        return c

    try:
        datos = vc.obtener_seguimiento_venta(sesion_vo, cli_vo, ventas[0])
    except Exception as e:  # noqa: BLE001
        c.error = f"CRM seguiment: {e}"
        return c
    if not datos:
        c.aviso = ("sense seguiment al CRM — "
                   + _almacen_estado_txt(sesion_vo, cli_vo, str(id_order)))
        return c

    c.transportista_id = datos.get("transportista_id")
    c.tracking = datos["num_seguimiento"]
    c.carrier_name = (fc.CARRIER_NAME_MAP.get(c.transportista_id, "")
                      if c.transportista_id else "")
    if not c.carrier_name:
        c.aviso = f"transportista desconegut (VO id={c.transportista_id})"
    return c


def cmd_marcar_enviado_francecasse(id_order_str: str, dry_run: bool) -> int:
    """Marca una comanda com a enviada a FranceCasse.
    `id_order_str` és l'id_order (N de la URL del detall, p.ex. 49572)."""
    try:
        id_order = int(id_order_str)
    except ValueError:
        print(f"ERROR: id_order FranceCasse invàlid: {id_order_str!r}", file=sys.stderr)
        return 1

    sesion_vo = vc.SesionVO()
    sesion_fc = fc.SesionFranceCasse()

    with httpx.Client(timeout=60.0) as cli_vo, fc.make_client(timeout=60.0) as cli_fc:
        # --- 1. CRM ---
        print(f"Buscant al CRM per a {id_order}...")
        try:
            c = _clasificar_en_vo(sesion_vo, cli_vo, id_order)
        except vc.SinCredencialesVOError as e:
            print(f"\n⚠ {e}", file=sys.stderr)
            return 1
        if c.error:
            print(f"ERROR: {c.error}", file=sys.stderr)
            return 1
        if c.aviso:
            print(f"ERROR: {c.aviso}", file=sys.stderr)
            return 1

        # --- 2. FranceCasse: estat actual ---
        print(f"Buscant la comanda {id_order} a FranceCasse...")
        try:
            detalle = fc.obtener_detalle(sesion_fc, cli_fc, id_order)
        except fc.SinCredencialesFranceCasseError as e:
            print(f"\n⚠ {e}")
            print("  Usa set_Credenciales_Francecasse.bat per configurar-les.")
            return 1
        except (fc.PedidoFranceCasseNoEncontradoError, fc.FranceCasseError,
                fc.FranceCasseLoginError) as e:
            print(f"ERROR: {e}", file=sys.stderr)
            return 1

        if detalle.estado_id == fc.ID_ESTADO_ENVIADO:
            print(f"La comanda {id_order} ja és '{detalle.estado}' a FranceCasse. "
                  "No cal fer res.")
            return 0
        if detalle.estado != fc.ESTADO_PENDENT:
            print(f"ERROR: la comanda {id_order} no és pendent "
                  f"(estat='{detalle.estado}').", file=sys.stderr)
            return 1

        # --- 3. Resum ---
        print(f"\n  Comanda FranceCasse : {id_order} ({detalle.referencia})")
        print(f"  Transportista       : {c.carrier_name}")
        print(f"  Tracking            : {c.tracking}")

        if dry_run:
            fc.marcar_enviado(sesion_fc, cli_fc, id_order,
                              c.carrier_name, c.tracking, dry_run=True)
            return 0

        # --- 4. Confirmació ---
        resp = input(
            f"\n¿Marcar la comanda {id_order} com a enviada a FranceCasse? "
            f"({c.carrier_name}, tracking={c.tracking}) Escriu SI per confirmar: ")
        if resp.strip().upper() != "SI":
            print("Cancel·lat.")
            return 1

        # --- 5. Execució ---
        try:
            fc.marcar_enviado(sesion_fc, cli_fc, id_order, c.carrier_name, c.tracking)
        except fc.FranceCasseError as e:
            _audit_log({"accio": "marcar_enviado_francecasse", "pedido": str(id_order),
                        "resultat": "ERROR", "error": str(e)})
            print(f"ERROR: {e}", file=sys.stderr)
            return 1

        _audit_log({"accio": "marcar_enviado_francecasse", "pedido": str(id_order),
                    "carrier_name": c.carrier_name, "tracking": c.tracking,
                    "resultat": "OK"})
        print(f"\n✔ Comanda {id_order} marcada com a enviada a FranceCasse.")
        return 0


def cmd_procesar_pendientes_francecasse(dry_run: bool) -> int:
    """Classifica i processa en bloc totes les comandes en 'Paiement accepté'."""
    sesion_vo = vc.SesionVO()
    sesion_fc = fc.SesionFranceCasse()

    with httpx.Client(timeout=60.0) as cli_vo, fc.make_client(timeout=60.0) as cli_fc:
        # --- 1. Llistar pendents ---
        print("Obtenint comandes pendents a FranceCasse...")
        try:
            pendents = fc.listar_pedidos_pendents(sesion_fc, cli_fc)
        except fc.SinCredencialesFranceCasseError as e:
            print(f"\n⚠ {e}")
            print("  Usa set_Credenciales_Francecasse.bat per configurar-les.")
            return 1
        except (fc.FranceCasseError, fc.FranceCasseLoginError) as e:
            print(f"ERROR: {e}", file=sys.stderr)
            return 1

        if not pendents:
            print("Cap comanda pendent a FranceCasse. Res a processar.")
            return 0
        print(f"  {len(pendents)} comanda(es) pendent(s).")

        # --- 2. Classificar ---
        print("Classificant (consulta CRM)...")
        clasifs: list[_ClasifFC] = []
        try:
            for i, ped in enumerate(pendents, 1):
                print(f"  [{i}/{len(pendents)}] {ped.id_order}", end="\r")
                clasifs.append(_clasificar_en_vo(sesion_vo, cli_vo,
                                                 ped.id_order, ped.referencia))
        except vc.SinCredencialesVOError as e:
            print(f"\n⚠ {e}", file=sys.stderr)
            return 1
        print(" " * 60, end="\r")

        # --- 3. Mostrar ---
        a_enviar = [c for c in clasifs if c.mode == "ok"]
        a_avisar = [c for c in clasifs if c.mode == "avisar"]
        fallos_cl = [c for c in clasifs if c.mode == "fallo"]

        if a_enviar:
            print(f"\nENVIAMENTS ({len(a_enviar)}):")
            for c in a_enviar:
                print(f"  {c.id_order:<8} {c.referencia:<10} {c.carrier_name}  "
                      f"tracking={c.tracking}")
        if a_avisar:
            print(f"\nREVISAR MANUALMENT ({len(a_avisar)}):")
            for c in a_avisar:
                print(f"  {c.id_order:<8} {c.referencia:<10} {c.aviso}")
        if fallos_cl:
            print(f"\nFALLOS EN CLASSIFICACIÓ ({len(fallos_cl)}):", file=sys.stderr)
            for c in fallos_cl:
                print(f"  {c.id_order:<8} {c.referencia:<10} {c.error}", file=sys.stderr)

        if not a_enviar:
            print("\nRes a processar.")
            return 0

        # --- 4. Dry-run ---
        if dry_run:
            print(f"\n[--dry-run] {len(a_enviar)} POST(s) que s'enviarien:")
            for c in a_enviar:
                fc.marcar_enviado(sesion_fc, cli_fc, c.id_order,
                                  c.carrier_name, c.tracking, dry_run=True)
            return 0

        # --- 5. Un sol "SI" per al lot ---
        resp = input(
            f"\n¿Marcar {len(a_enviar)} comanda(es) com a enviades a FranceCasse? "
            "Escriu SI per confirmar: ")
        if resp.strip().upper() != "SI":
            print("Cancel·lat, no s'ha escrit res.")
            return 1

        # --- 6. Execució ---
        ok: list[int] = []
        fallos: list[int] = []
        for c in a_enviar:
            try:
                fc.marcar_enviado(sesion_fc, cli_fc, c.id_order,
                                  c.carrier_name, c.tracking)
                _audit_log({"accio": "marcar_enviado_francecasse",
                            "pedido": str(c.id_order),
                            "carrier_name": c.carrier_name, "tracking": c.tracking,
                            "resultat": "OK"})
                print(f"  ✔ {c.id_order} marcada com a enviada")
                ok.append(c.id_order)
            except Exception as e:  # noqa: BLE001
                _audit_log({"accio": "marcar_enviado_francecasse",
                            "pedido": str(c.id_order),
                            "resultat": "ERROR", "error": str(e)})
                print(f"  ⚠ ERROR {c.id_order}: {e}", file=sys.stderr)
                fallos.append(c.id_order)

        # --- 7. Resum ---
        print(f"\n{'=' * 48}")
        print(f"Enviaments : {len(ok):>3} ok  {len(fallos):>3} fallos")
        if a_avisar:
            print(f"Revisar    : {len(a_avisar):>3} comanda(es) a gestionar manualment")
        return 0 if not fallos else 1
