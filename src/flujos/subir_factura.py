"""Flujo: subir factura a Opisto + helpers de listado."""

from __future__ import annotations

import sys
from datetime import datetime

import httpx

import recomotor_conectors.marketplaces.opisto.client as oc
import src.crm.vo_client as vc


def _nombre_cliente_desde_commande(commande) -> str:
    cliente_el = oc._hijo(commande, "Client")  # noqa: SLF001
    partes = [oc._texto(oc._hijo(cliente_el, campo))  # noqa: SLF001
              for campo in ("Titre", "Nom", "Prenom")]
    return " ".join(p for p in partes if p).strip()


def _fecha_dd_mm_aaaa(texto_iso: str) -> str:
    if not texto_iso:
        return ""
    try:
        return datetime.fromisoformat(texto_iso.split(".")[0]).strftime("%d/%m/%Y")
    except ValueError:
        return texto_iso


def _resolver_venta_y_pdf(pedido: str) -> tuple[bytes, str]:
    """Devuelve (pdf_bytes, nombre_fichero). Lanza si no encuentra nada
    reconocible — nunca sube un PDF a ciegas."""
    with httpx.Client(timeout=40.0) as cli:
        sesion = vc.SesionVO()
        data = vc.buscar_ventas_por_pedido(sesion, cli, pedido)
        ventas = vc.lista_desde_respuesta(data)
        if not ventas:
            raise RuntimeError(f"No se encontró ninguna venta en VO para el pedido {pedido}.")
        if len(ventas) > 1:
            print(f"Aviso: {len(ventas)} ventas coinciden con {pedido!r} — se usa la primera.")
        venta = ventas[0]
        factura_id = vc.extraer_factura_id_de_venta(venta)
        codigo = vc.extraer_codigo_factura(venta) or f"Factura_{factura_id}"
        respuesta_pdf = vc.generar_pdf_factura(sesion, cli, factura_id)
        url_pdf = vc.extraer_url_pdf(respuesta_pdf)
    pdf_bytes = vc.descargar_pdf(url_pdf)
    nombre = codigo if codigo.lower().endswith(".pdf") else f"{codigo}.pdf"
    return pdf_bytes, nombre


def cmd_listar(casse_id_arg: str | None) -> int:
    sesion_op = oc.SesionOpisto()
    casse_id = int(casse_id_arg) if casse_id_arg else int(sesion_op.casse_id)
    with httpx.Client(timeout=60.0) as cli:
        try:
            oc.reset_order_indicators_cache(sesion_op, cli)
        except Exception:  # noqa: BLE001
            pass
        indicadores = oc.get_order_indicators(sesion_op, cli)
        print(f"Opisto indica {indicadores.n_por_preparar} pedido(s) por preparar, "
              f"{indicadores.n_por_enviar} por enviar (casse {casse_id}).\n")
        pendientes = oc.listar_pedidos_pendientes(sesion_op, cli, casse_id)
    if not pendientes:
        print("Ningún pedido pendiente de factura ahora mismo.")
        return 0
    print(f"{len(pendientes)} pedido(s) con factura pendiente (Statut=Commande):\n")
    for p in pendientes:
        print(f"  {p.id}  {p.fecha:<20}  {p.total:>10}€  {p.cliente}")
    return 0


def cmd_inspeccionar_vo(pedido: str) -> int:
    with httpx.Client(timeout=40.0) as cli:
        sesion = vc.SesionVO()
        print(f"--- /ventas?search={pedido} ---")
        try:
            data = vc.buscar_ventas_por_pedido(sesion, cli, pedido)
        except vc.SinCredencialesVOError as e:
            print(f"ERROR: {e}", file=sys.stderr)
            return 1
        except httpx.HTTPStatusError as e:
            print(f"ERROR HTTP {e.response.status_code}: {e.response.text[:500]}",
                  file=sys.stderr)
            return 1
        print(data)

        try:
            ventas = vc.lista_desde_respuesta(data)
        except vc.VOFormatoInesperadoError as e:
            print(f"\n(No se pudo listar ventas automáticamente: {e})")
            return 0
        if not ventas:
            print("\nNinguna venta encontrada para ese pedido.")
            return 0
        print(f"\n{len(ventas)} venta(s) encontrada(s). Primera:")
        print(ventas[0])

        try:
            factura_id = vc.extraer_factura_id_de_venta(ventas[0])
        except vc.VOFormatoInesperadoError as e:
            print(f"\n(No se pudo extraer el id de factura: {e})")
            return 0
        print(f"\nfactura_id extraído: {factura_id}")

        print(f"\n--- /facturas/generate_pdf/{factura_id} ---")
        respuesta_pdf = vc.generar_pdf_factura(sesion, cli, factura_id)
        print(respuesta_pdf)
        try:
            url_pdf = vc.extraer_url_pdf(respuesta_pdf)
            print(f"\nURL de PDF extraída: {url_pdf}")
        except vc.VOFormatoInesperadoError as e:
            print(f"\n(No se pudo extraer la URL del PDF: {e})")
    return 0


def cmd_subir(pedido_str: str, casse_id_arg: str | None, dry_run: bool) -> int:
    order_id = int(pedido_str)
    sesion_op = oc.SesionOpisto()
    casse_id = int(casse_id_arg) if casse_id_arg else int(sesion_op.casse_id)

    print(f"Buscando factura en VentaOnline para el pedido {order_id}...")
    try:
        pdf_bytes, nombre_pdf = _resolver_venta_y_pdf(pedido_str)
    except (vc.SinCredencialesVOError, vc.VOFormatoInesperadoError, RuntimeError) as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 1
    print(f"  PDF encontrado: {nombre_pdf} ({len(pdf_bytes)} bytes)")

    with httpx.Client(timeout=60.0) as cli:
        print(f"Consultando pedido {order_id} (casse {casse_id}) en Opisto...")
        try:
            commande = oc.get_commande(sesion_op, cli, order_id, casse_id)
        except oc.SinCredencialesOpistoError as e:
            print(f"ERROR: {e}", file=sys.stderr)
            return 1

        try:
            resumen = oc.commande_resumen(commande)
            print(f"  Pedido: {resumen}")
            if not resumen["id"]:
                print("ERROR: Opisto no devolvió el pedido completo (respuesta vacía/"
                      "degradada) — reintenta en unos segundos.", file=sys.stderr)
                return 1

            if resumen["statut"] != "Commande":
                print(f"ERROR: el pedido ya tiene Statut={resumen['statut']!r} — "
                      "probablemente ya se subió la factura antes. Abortado, no se reprocesa.",
                      file=sys.stderr)
                return 1

            if not dry_run:
                respuesta = input(
                    f"\n¿Subir '{nombre_pdf}' al pedido {order_id} y marcarlo como "
                    "CommandeTraitee EN OPISTO REAL? Escribe SI para confirmar: ")
                if respuesta.strip().upper() != "SI":
                    print("Cancelado, no se ha escrito nada.")
                    return 1

            # API 3.12: FraisContreRemb ya no viene en el pedido (ver el conector).
            frais = oc.get_frais_contre_remboursement(sesion_op, cli)
            if dry_run:
                print("(--dry-run: no se sube el PDF de verdad, se usa un "
                      "DuplicateInvoiceId de mentira solo para construir el XML)")
                mutado = oc.mutar_commande_para_factura(
                    commande, duplicate_invoice_id="0", frais_contre_remb=frais)
                cuerpo = oc.construir_peticion_alter_commande(mutado)
                print("\n--- XML que se mandaría a AlterCommande (--dry-run, no se envía) ---")
                print(cuerpo.decode("utf-8"))
                return 0

            # Validar antes de subir el PDF (ver _subir_factura_pedido).
            oc.mutar_commande_para_factura(commande, duplicate_invoice_id="0", frais_contre_remb=frais)
            print("Subiendo factura (AddCommandeInvoice)...")
            duplicate_invoice_id = oc.add_invoice(
                sesion_op, cli, pdf_bytes, nombre_pdf, casse_id, order_id)
            print(f"  DuplicateInvoiceId devuelto: {duplicate_invoice_id}")

            mutado = oc.mutar_commande_para_factura(
                commande, duplicate_invoice_id=duplicate_invoice_id,
                frais_contre_remb=frais)

            print("Confirmando (AlterCommande)...")
            resultado = oc.alter_commande(sesion_op, cli, mutado)
            print(f"  AlterCommande devolvió: {resultado}")

            print("Releyendo el pedido para confirmar...")
            confirmacion = oc.get_commande(sesion_op, cli, order_id, casse_id)
            resumen_final = oc.commande_resumen(confirmacion)
            print(f"  Estado final: {resumen_final}")
            if resumen_final["statut"] == "CommandeTraitee":
                print("\n✔ Factura subida y pedido marcado como tramitado.")
                return 0
            print("\n⚠ Opisto no confirmó el cambio de estado esperado — revísalo a mano "
                  "en Opisto Connect antes de repetir.", file=sys.stderr)
            return 1
        finally:
            oc.liberar_commande_silencioso(sesion_op, cli, order_id)


def _subir_factura_pedido(sesion_op: oc.SesionOpisto, cli: httpx.Client, casse_id: int,
                          pedido_id: str, *, dry_run: bool = False,
                          log=print) -> tuple[str, str]:
    """Sube a Opisto la factura de UN pedido YA CONFIRMADO por el usuario y lo
    deja tramitado. Devuelve (resultado, detalle) con resultado en
    "ok" | "omitido" | "no_verificado" | "simulado" | "fallo"; nunca lanza.

    Extraído de cmd_subir_todas (03/11/2026) para que la app VOTools haga
    exactamente lo mismo que la consola. En ``dry_run`` hace todas las
    lecturas y construye el XML, pero no sube nada.
    """
    order_id = int(pedido_id)
    try:
        log("  Buscando factura en VentaOnline...")
        pdf_bytes, nombre_pdf = _resolver_venta_y_pdf(pedido_id)
        log(f"  PDF: {nombre_pdf} ({len(pdf_bytes)} bytes)")

        commande = oc.get_commande(sesion_op, cli, order_id, casse_id)
        resumen = oc.commande_resumen(commande)
        if not resumen["id"]:
            log("  ERROR: respuesta vacía/degradada de Opisto — se omite "
                "(reintenta luego a mano con 'subir').")
            return "fallo", "Respuesta vacía/degradada de Opisto — reintentar luego."
        if resumen["statut"] != "Commande":
            log(f"  Ya tiene Statut={resumen['statut']!r} — se omite, no "
                "se reprocesa.")
            return "omitido", f"Ya tiene Statut={resumen['statut']!r}, no se reprocesa."

        # API 3.12: FraisContreRemb ya no viene en el pedido (ver el conector).
        frais = oc.get_frais_contre_remboursement(sesion_op, cli)
        if dry_run:
            oc.construir_peticion_alter_commande(
                oc.mutar_commande_para_factura(commande, duplicate_invoice_id="0", frais_contre_remb=frais))
            return "simulado", f"{nombre_pdf} encontrada; no se ha subido."

        # Antes de subir el PDF: si el Commande no se puede tramitar (p. ej. la
        # API 3.12 ya no trae Casse.FraisContreRemboursement, 17/11/2026), falla
        # aquí y no deja un PDF huérfano en Opisto con el pedido sin tramitar.
        oc.mutar_commande_para_factura(commande, duplicate_invoice_id="0", frais_contre_remb=frais)
        log("  Subiendo factura (AddCommandeInvoice)...")
        duplicate_invoice_id = oc.add_invoice(
            sesion_op, cli, pdf_bytes, nombre_pdf, casse_id, order_id)
        mutado = oc.mutar_commande_para_factura(
            commande, duplicate_invoice_id=duplicate_invoice_id,
                frais_contre_remb=frais)

        log("  Confirmando (AlterCommande)...")
        oc.alter_commande(sesion_op, cli, mutado)

        confirmacion = oc.get_commande(sesion_op, cli, order_id, casse_id)
        resumen_final = oc.commande_resumen(confirmacion)
        if resumen_final["statut"] == "CommandeTraitee":
            log("  ✔ Tramitado.")
            return "ok", f"{nombre_pdf} subida; pedido tramitado."
        log("  ⚠ Opisto no confirmó el estado esperado — revisar a mano.")
        return "no_verificado", "Opisto no confirmó el estado esperado — revisar a mano."
    except Exception as e:  # noqa: BLE001
        log(f"  ERROR: {e}")
        return "fallo", str(e)
    finally:
        oc.liberar_commande_silencioso(sesion_op, cli, order_id)


def cmd_subir_todas(casse_id_arg: str | None, limite: int | None) -> int:
    sesion_op = oc.SesionOpisto()
    casse_id = int(casse_id_arg) if casse_id_arg else int(sesion_op.casse_id)

    with httpx.Client(timeout=60.0) as cli:
        pendientes = oc.listar_pedidos_pendientes(sesion_op, cli, casse_id)
    if not pendientes:
        print("Ningún pedido pendiente de factura ahora mismo.")
        return 0
    if limite:
        pendientes = pendientes[:limite]
        print(f"(limitando a los primeros {limite} — usa --limite para ampliarlo, "
              "o sin --limite para procesarlos todos)")

    print(f"\n{len(pendientes)} pedido(s) pendientes de factura:\n")
    for p in pendientes:
        print(f"  {p.id}  {p.total:>10}€  {p.cliente}")

    respuesta = input(
        f"\n¿Subir la factura y marcar como tramitados estos {len(pendientes)} "
        "pedidos EN OPISTO REAL? Se pregunta solo aquí, una vez — no se pedirá "
        "confirmación pedido a pedido. Escribe SI para confirmar: ")
    if respuesta.strip().upper() != "SI":
        print("Cancelado, no se ha escrito nada.")
        return 1

    ok: list[str] = []
    omitidos: list[str] = []
    fallos: list[str] = []
    with httpx.Client(timeout=60.0) as cli:
        for i, p in enumerate(pendientes, 1):
            print(f"\n[{i}/{len(pendientes)}] Pedido {p.id} ({p.cliente})...")
            resultado, _ = _subir_factura_pedido(sesion_op, cli, casse_id, p.id)
            if resultado == "ok":
                ok.append(p.id)
            elif resultado == "omitido":
                omitidos.append(p.id)
            else:
                fallos.append(p.id)

    print(f"\n{'=' * 50}")
    print(f"{len(ok)} factura(s) subida(s) correctamente.")
    if omitidos:
        print(f"{len(omitidos)} ya estaban tramitadas, omitidas: {', '.join(omitidos)}")
    if fallos:
        print(f"{len(fallos)} con error, revisar a mano: {', '.join(fallos)}")
    return 0 if not fallos else 1
