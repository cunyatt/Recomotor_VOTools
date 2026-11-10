"""Flujos: marcar enviado a Opisto (REST) i a Ecooparts."""

from __future__ import annotations

import json
import re
import sys
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

import httpx

import src.marketplaces.almacen.client as al
import recomotor_conectors.marketplaces.ecooparts.client as ec
import recomotor_conectors.marketplaces.opisto.client as oc
import src.marketplaces.ricambipro.client as rp
import src.crm.vo_client as vc


# --- Errors específics del flux de rotura de stock --------------------------

class AlternativaExistenteError(RuntimeError):
    """La incidència té step 42 'Se envia alternativa' — no cancel·lar."""


class OtraIncidenciaError(RuntimeError):
    """La incidència no és de fallo_stock (tipo_incidencia_id != 5)."""


class RoturaInconsistentError(RuntimeError):
    """Dades inconsistents al CRM/Ecooparts que impedeixen processar la rotura."""


# --- Audit log ---------------------------------------------------------------

def _audit_log_path() -> Path:
    from src.lib.credencials import appdata_dir
    return appdata_dir() / "ecooparts_audit.jsonl"


def _audit_log(entry: dict) -> None:
    """Afegeix una entrada JSONL al log d'auditoria."""
    entry["ts"] = datetime.now(timezone.utc).isoformat()
    try:
        with _audit_log_path().open("a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")
    except OSError:
        pass

# Mapa transportista_id de VO → nom a enviar a Ecooparts.
# ids 22 i 39 tots dos "DHL" (Parcel i Express) per a Ecooparts.
_TRANSPORTISTA_EC: dict[int, str] = {22: "DHL", 39: "DHL", 28: "DB Schenker"}


def _buscar_seguimiento_en_vo(sesion_vo: vc.SesionVO, cli: httpx.Client,
                               order_id: int) -> dict | None:
    try:
        data_vo = vc.buscar_ventas_por_pedido(sesion_vo, cli, str(order_id))
        ventas_vo = vc.lista_desde_respuesta(data_vo)
    except Exception as e:  # noqa: BLE001
        print(f"  (VO: error al buscar pedido — {e})")
        return None
    if not ventas_vo:
        return None
    if len(ventas_vo) == 1 and vc.es_venta_cancelada(ventas_vo[0]):
        datos_parciales = vc.extraer_datos_seguimiento_de_venta(ventas_vo[0])
        id_ref = (datos_parciales or {}).get("id_referencia_plataforma", "")
        return {"cancelado": True, "id_referencia_plataforma": id_ref}
    return vc.obtener_seguimiento_venta(sesion_vo, cli, ventas_vo[0])


def _almacen_estado_txt(sesion_vo: vc.SesionVO, cli: httpx.Client, codigo_pedido: str) -> str:
    """Text curt amb l'estat a Almacén, per afegir als missatges de 'sense
    seguiment' d'Ecooparts/Opisto/RicambiPro — purament informatiu, mai
    bloqueja el flux ni llença si Almacén falla."""
    try:
        return al.formatear_estados(al.buscar_estados_almacen(sesion_vo, cli, codigo_pedido))
    except al.AlmacenError as e:
        return f"Almacén: error consultant ({e})"


# Factura ABANS de l'enviament (28/10/2026, a petició de l'usuari). A Ecooparts,
# pujar la factura d'un pedido ENVIADO el torna a Pagado i n'esborra l'enviament
# (confirmat amb 48 pedidos); per això es puja ABANS de marcar-lo Enviado i no
# després. Aquest ordre (en un pedido a Pagado) és el que encara s'ha de confirmar
# amb un pedido real: per això es comprova l'estat final (_comprovar_final).
# No es puja factura si el pedido està cancel·lat (rotura_total) ni en rotura
# parcial (la factura de la venda sencera pot no correspondre).
_FACTURA_ANTES_ENVIO_ACTIVA = True


def _subir_factura_antes_envio(sesion_ec: ec.SesionEcooparts, cli_ec,
                               sesion_vo: vc.SesionVO, cli_vo: httpx.Client,
                               codigo_pedido: str, idpedido: str) -> tuple[str, bool]:
    """Abans de marcar un enviament normal a Ecooparts, puja la factura de VO si el
    pedido encara no en té. MAI llença ni impedeix l'enviament (enviar és el
    prioritari): retorna (text d'estat, factura_pujada_ara). Si no es pot pujar
    (VO sense factura, pedido amb devolució, error...), l'enviament continua i es
    pot reintentar després amb `procesar-facturas-ecooparts`."""
    if not _FACTURA_ANTES_ENVIO_ACTIVA:
        return "DESACTIVADA — no es puja", False

    # Import local: subir_factura_ecooparts importa _audit_log d'aquest mòdul.
    from src.flujos import subir_factura_ecooparts as sf

    try:
        if ec.tiene_factura(sesion_ec, cli_ec, idpedido):
            return "ja en tenia (no es torna a pujar)", False
        c = sf._clasificar_en_vo(sesion_vo, cli_vo, codigo_pedido, idpedido)
        if c.error or c.aviso:
            motiu = c.error or c.aviso
            _audit_log({"accio": "subir_factura_ecooparts", "pedido": codigo_pedido,
                        "resultat": "OMES", "motiu": motiu})
            return (f"NO pujada ({motiu}) — l'enviament continua; es pot reintentar "
                    "amb procesar-facturas-ecooparts"), False
        octets = sf._subir(sesion_ec, cli_ec, sesion_vo, cli_vo, c)
        _audit_log({"accio": "subir_factura_ecooparts", "pedido": codigo_pedido,
                    "factura": c.nombre_pdf, "bytes": octets, "resultat": "OK"})
        return f"{c.nombre_pdf} pujada", True
    except Exception as e:  # noqa: BLE001 — l'enviament ha de continuar igualment
        _audit_log({"accio": "subir_factura_ecooparts", "pedido": codigo_pedido,
                    "resultat": "ERROR", "error": str(e)})
        return (f"ERROR pujant-la ({e}) — l'enviament continua; es pot reintentar "
                "amb procesar-facturas-ecooparts"), False


def _comprovar_final(sesion_ec: ec.SesionEcooparts, cli_ec, idpedido: str,
                     tracking: str, factura_pujada: bool) -> str:
    """Després d'enviar: comprova que el pedido és Enviado amb el seu seguiment i,
    si se n'ha pujat la factura, que hi consta. Retorna "" si tot és correcte o un
    avís (mai llença)."""
    try:
        v = ec.obtener_piezas_vpe(sesion_ec, cli_ec, idpedido)
        if v.idestado != str(ec.ESTAT_ENVIADO) or v.tracking != ec._strip_quotes(tracking):
            return (f"⚠ després d'enviar consta idestado={v.idestado!r}, "
                    f"tracking={v.tracking!r}: REVISAR el pedido")
        if factura_pujada and not ec.tiene_factura(sesion_ec, cli_ec, idpedido):
            return "⚠ la factura no consta després d'enviar: REVISAR el pedido"
        return ""
    except Exception as e:  # noqa: BLE001
        return f"⚠ no s'ha pogut comprovar l'estat final ({e})"


def cmd_marcar_enviado(pedido_str: str, casse_id_arg: str | None, dry_run: bool) -> int:
    order_id = int(pedido_str)
    sesion_vo = vc.SesionVO()

    with httpx.Client(timeout=60.0) as cli:
        print(f"Buscando seguimiento en VentaOnline para el pedido {order_id}...")
        datos = _buscar_seguimiento_en_vo(sesion_vo, cli, order_id)
        if not datos:
            estado_almacen = _almacen_estado_txt(sesion_vo, cli, str(order_id))
            print("ERROR: sin datos de seguimiento en VentaOnline — "
                  f"el pedido no tiene envio registrado todavia. {estado_almacen}",
                  file=sys.stderr)
            return 1

        print(f"  Transportista : {datos['transportista']}")
        print(f"  No seguimiento: {datos['num_seguimiento']}")
        print(f"  Ref plataforma: {datos['id_referencia_plataforma']}")

        if dry_run:
            print(f"\n[--dry-run] POST /api/v1.0/orders/{order_id}/status")
            print(f"  externalId     = {datos['id_referencia_plataforma']}")
            print(f"  shippingStatus = 3")
            print(f"  carrierName    = {datos['transportista']}")
            print(f"  trackingNumber = {datos['num_seguimiento']}")
            return 0

        respuesta = input(
            f"\n¿Marcar el pedido {order_id} como ENVIADO en Opisto? "
            f"(transportista={datos['transportista']}, "
            f"n={datos['num_seguimiento']}) "
            "Escribe SI para confirmar: ")
        if respuesta.strip().upper() != "SI":
            print("Cancelado, no se ha escrito nada.")
            return 1

        print("Autenticando en API REST de Opisto (opisto.pro)...")
        try:
            token = oc.auth_opisto_pro(cli)
        except oc.SesionOpistoError as e:
            print(f"ERROR: {e}", file=sys.stderr)
            return 1

        print("Actualizando estado (POST /api/v1.0/orders/{order_id}/status)...")
        try:
            resultado = oc.actualizar_estado_enviado_pro(
                cli, token, order_id,
                external_id=datos["id_referencia_plataforma"],
                carrier_name=datos["transportista"],
                tracking_number=datos["num_seguimiento"])
        except oc.SesionOpistoError as e:
            print(f"ERROR: {e}", file=sys.stderr)
            return 1

        print(f"  Respuesta Opisto: {resultado or '(vacia)'}")
        print("\n✔ Pedido marcado como enviado en Opisto.")
        return 0


@dataclass
class _ClasifOpisto:
    """Un pedido d'Opisto pendent de marcar (enviat o cancel·lat). Només lectura."""
    pedido: oc.PedidoLigero
    modo: str  # "enviar" | "cancelar" | "sin_seguimiento" | "fallo"
    datos: dict = field(default_factory=dict)
    aviso: str = ""
    error: str = ""


def _clasificar_envio_opisto(sesion_op: oc.SesionOpisto, sesion_vo: vc.SesionVO,
                             cli: httpx.Client, casse_id: int,
                             p: oc.PedidoLigero) -> _ClasifOpisto:
    """Decideix què cal fer amb UN pedido d'Opisto no enviat. Mai escriu res.
    Extret de cmd_listar_por_enviar (03/11/2026) perquè l'app VOTools decideixi
    exactament igual que la consola."""
    if p.statut == "Remboursement":
        datos_vo = _buscar_seguimiento_en_vo(sesion_vo, cli, int(p.id))
        id_ref = (datos_vo or {}).get("id_referencia_plataforma", "")
        return _ClasifOpisto(p, "cancelar",
                             {"cancelado": True, "id_referencia_plataforma": id_ref})

    try:
        commande = oc.get_commande(sesion_op, cli, int(p.id), casse_id)
    except Exception as e:  # noqa: BLE001
        return _ClasifOpisto(p, "fallo", error=f"error al consultar ({e})")
    datos_envio = oc.extraer_datos_envio(commande)
    oc.liberar_commande_silencioso(sesion_op, cli, int(p.id))
    if not datos_envio:
        datos_envio = _buscar_seguimiento_en_vo(sesion_vo, cli, int(p.id))
    if datos_envio:
        if datos_envio.get("cancelado"):
            return _ClasifOpisto(p, "cancelar", datos_envio)
        return _ClasifOpisto(p, "enviar", datos_envio)
    return _ClasifOpisto(p, "sin_seguimiento",
                         aviso=_almacen_estado_txt(sesion_vo, cli, str(p.id)))


def _actualizar_estado_opisto(cli: httpx.Client, token: str, c: _ClasifOpisto) -> None:
    """Escriu a Opisto l'estat d'UN pedido JA CONFIRMAT: enviat (3) amb
    transportista i seguiment, o cancel·lat (5). Llença SesionOpistoError."""
    if c.modo == "cancelar":
        oc.actualizar_estado_enviado_pro(
            cli, token, int(c.pedido.id),
            external_id=c.datos["id_referencia_plataforma"],
            carrier_name="",
            tracking_number="",
            shipping_status=5)
        return
    oc.actualizar_estado_enviado_pro(
        cli, token, int(c.pedido.id),
        external_id=c.datos["id_referencia_plataforma"],
        carrier_name=c.datos["transportista"],
        tracking_number=c.datos["num_seguimiento"],
        shipping_status=3)


def cmd_listar_por_enviar(casse_id_arg: str | None, limite: int | None,
                          marcar_todos: bool = False) -> int:
    sesion_op = oc.SesionOpisto()
    sesion_vo = vc.SesionVO()
    casse_id = int(casse_id_arg) if casse_id_arg else int(sesion_op.casse_id)
    with httpx.Client(timeout=60.0) as cli:
        todos = oc.listar_pedidos(sesion_op, cli, casse_id)
        candidatos = [p for p in todos if p.statut_livraison != "Send"]
        print(f"{len(candidatos)} de {len(todos)} pedidos NO están en StatutLivraison=Send.")
        if limite:
            candidatos = candidatos[:limite]
            print(f"(limitando el escaneo de detalle a los primeros {limite} — usa "
                  "--limite para ampliarlo, o sin --limite para escanearlos todos)")

        listos: list[_ClasifOpisto] = []
        cancelar: list[_ClasifOpisto] = []
        sin_seguimiento: list[_ClasifOpisto] = []
        for i, p in enumerate(candidatos, 1):
            print(f"  [{i}/{len(candidatos)}] consultando pedido {p.id}...  ", end="\r")
            c = _clasificar_envio_opisto(sesion_op, sesion_vo, cli, casse_id, p)
            if c.modo == "fallo":
                print(f"\n  {p.id}: {c.error}, se omite")
            elif c.modo == "cancelar":
                cancelar.append(c)
            elif c.modo == "enviar":
                listos.append(c)
            else:
                sin_seguimiento.append(c)
        print(" " * 60, end="\r")

    if not listos and not cancelar and not sin_seguimiento:
        print("Ningún pedido con transportista/seguimiento cargado y pendiente de "
              "marcar como enviado ahora mismo.")
        return 0

    if sin_seguimiento:
        print(f"\n{len(sin_seguimiento)} pedido(s) SIN seguimiento en VO todavía "
              "(estado en Almacén, para revisar):\n")
        for c in sin_seguimiento:
            print(f"  {c.pedido.id}  {c.pedido.cliente:<30}  {c.aviso}")

    if listos:
        print(f"\n{len(listos)} pedido(s) con seguimiento cargado, listos para marcar "
              "como ENVIADO:\n")
        for c in listos:
            print(f"  {c.pedido.id}  {c.pedido.cliente:<30}  {c.datos['transportista']:<15}"
                  f"  {c.datos['num_seguimiento']}")

    if cancelar:
        print(f"\n{len(cancelar)} pedido(s) reembolsados en VO — se marcarán como "
              "CANCELADO en Opisto:\n")
        for c in cancelar:
            print(f"  {c.pedido.id}  {c.pedido.cliente}")

    if not marcar_todos:
        print("\nUsa la opción 5 del menú para marcar uno, o la opción 4 ya incluye "
              "la opción de marcarlos todos al final del listado.")
        return 0

    total_acciones = len(listos) + len(cancelar)
    respuesta = input(
        f"\n¿Procesar estos {total_acciones} pedidos "
        f"({len(listos)} enviados, {len(cancelar)} cancelados) en Opisto? "
        "Escribe SI para confirmar: ")
    if respuesta.strip().upper() != "SI":
        print("Cancelado, no se ha escrito nada.")
        return 1

    with httpx.Client(timeout=60.0) as cli:
        print("\nAutenticando en API REST de Opisto (opisto.pro)...")
        try:
            token = oc.auth_opisto_pro(cli)
        except oc.SesionOpistoError as e:
            print(f"ERROR: {e}", file=sys.stderr)
            return 1

        ok: list[str] = []
        fallos: list[str] = []
        for i, c in enumerate(listos, 1):
            print(f"  [{i}/{len(listos)}] Pedido {c.pedido.id} — {c.datos['transportista']}"
                  f" {c.datos['num_seguimiento']}...")
            try:
                _actualizar_estado_opisto(cli, token, c)
                print(f"    ✔ OK")
                ok.append(c.pedido.id)
            except oc.SesionOpistoError as e:
                print(f"    ⚠ ERROR: {e}")
                fallos.append(c.pedido.id)

        for i, c in enumerate(cancelar, 1):
            print(f"  [C{i}/{len(cancelar)}] Pedido {c.pedido.id} — CANCELAR...")
            try:
                _actualizar_estado_opisto(cli, token, c)
                print(f"    ✔ OK (cancelado)")
                ok.append(c.pedido.id)
            except oc.SesionOpistoError as e:
                print(f"    ⚠ ERROR: {e}")
                fallos.append(c.pedido.id)

    print(f"\n{'=' * 50}")
    print(f"{len(ok)} pedido(s) procesados ({len(listos)} enviados, {len(cancelar)} cancelados).")
    if fallos:
        print(f"{len(fallos)} con error, revisar a mano: {', '.join(fallos)}")
    return 0 if not fallos else 1


def _decidir_mode_ecooparts(
    sesion_vo: vc.SesionVO,
    cli: httpx.Client,
    venta: dict,
    codigo_pedido: str,
) -> tuple[str, list[str]]:
    """Determina el mode de processament i les peces cancel·lades.

    Retorna (mode, codis_cancelats) on mode és:
      "enviado_normal"  — sense rotura
      "rotura_total"    — totes les peces cancel·lades (DVO o incidència total)
      "rotura_parcial"  — algunes peces cancel·lades (CVO o incidència parcial)

    Lança AlternativaExistenteError si hi ha step 42 a la incidència.
    Lança RoturaInconsistentError si les dades no permeten processar la rotura.
    """
    totes_peces = [
        str(p.get("id_referencia_plataforma") or "").strip()
        for p in (venta.get("piezas") or [])
        if isinstance(p, dict) and str(p.get("id_referencia_plataforma") or "").strip()
    ]
    venta_id = int(venta.get("id") or 0)

    if venta.get("es_devolucion"):
        # Flux de devolució: buscar DVO (total) o CVO (parcial)
        try:
            devolucions = vc.obtener_devoluciones(sesion_vo, cli, codigo_pedido)
        except Exception as e:  # noqa: BLE001
            print(f"  (CRM: error buscant devolucions — {e})")
            return "enviado_normal", []

        dvos = [d for d in devolucions if d.numero.upper().startswith("DVO")]
        cvos = [d for d in devolucions if d.numero.upper().startswith("CVO")]

        if dvos:
            codis = [p.id_referencia_plataforma for d in dvos for p in d.piezas]
            if not codis:
                codis = list(totes_peces)  # DVO sense peces explícites = total
            return "rotura_total", codis

        if cvos:
            codis = [p.id_referencia_plataforma for d in cvos for p in d.piezas]
            if not codis:
                raise RoturaInconsistentError(
                    f"CVO trobat però sense peces. Revisar {codigo_pedido} manualment.")
            return "rotura_parcial", codis

        return "enviado_normal", []

    else:
        # Sense devolució: buscar incidències de fallo_stock (sempre, no depèn de incidencia_abierta)
        if not venta_id:
            return "enviado_normal", []
        # Cal cercar per número PVO (venta.presupuesto.numero), no per codi EP
        numero_pvo = str((venta.get("presupuesto") or {}).get("numero") or "").strip()
        if not numero_pvo:
            return "enviado_normal", []
        try:
            incidencias = vc.obtener_incidencias(sesion_vo, cli, numero_pvo, venta_id)
        except Exception as e:  # noqa: BLE001
            print(f"  (CRM: error buscant incidències — {e})")
            return "enviado_normal", []

        inc_stock = [i for i in incidencias if i.tipo_incidencia_id == 5]
        if not inc_stock:
            return "enviado_normal", []

        inc = inc_stock[0]
        # step_id 42 = "¿Se ha abonado?"; si comentario == "Se envia alternativa" → no cancel·lar
        step_42 = next((s for s in inc.steps if s.step_id == 42), None)
        if step_42 and step_42.comentario.strip().lower() == "se envia alternativa":
            raise AlternativaExistenteError(
                f"Incidència {inc.id}: step 42 resposta 'Se envia alternativa' — "
                "no cancel·lar. Gestionar manualment.")

        codis = [p.id_referencia_plataforma for p in inc.piezas]
        if not codis:
            raise RoturaInconsistentError(
                f"Incidència {inc.id} de fallo_stock sense peces. "
                f"Revisar {codigo_pedido} manualment.")

        if set(codis) >= set(totes_peces):
            return "rotura_total", codis
        return "rotura_parcial", codis


def cmd_marcar_enviado_ecooparts(codigo_pedido: str, dry_run: bool) -> int:
    if not re.fullmatch(r"EP\d+", codigo_pedido):
        print(
            f"ERROR: codi de pedido invàlid {codigo_pedido!r} — "
            "ha de ser 'EP' seguit de dígits (p.ex. EP14320423505).",
            file=sys.stderr)
        return 1

    sesion_vo = vc.SesionVO()
    sesion_ec = ec.SesionEcooparts()

    with httpx.Client(timeout=60.0) as cli_vo, ec.make_client(timeout=60.0) as cli_ec:
        # --- 1. CRM: cercar venda ---
        print(f"Buscant al CRM per a {codigo_pedido}...")
        try:
            data_vo = vc.buscar_ventas_por_pedido(sesion_vo, cli_vo, codigo_pedido)
            ventas_vo = vc.lista_desde_respuesta(data_vo)
        except vc.SinCredencialesVOError as e:
            print(f"\n⚠ {e}", file=sys.stderr)
            return 1
        except (vc.VOFormatoInesperadoError, Exception) as e:  # noqa: BLE001
            print(f"ERROR al cercar al CRM: {e}", file=sys.stderr)
            return 1

        if not ventas_vo:
            print(f"ERROR: no s'ha trobat cap venda al CRM per a {codigo_pedido}.",
                  file=sys.stderr)
            return 1

        venta = ventas_vo[0]

        # --- 2. Decidir mode (enviado_normal / rotura_total / rotura_parcial) ---
        print("  Determinant mode de processament...")
        try:
            mode, codis_cancelats = _decidir_mode_ecooparts(
                sesion_vo, cli_vo, venta, codigo_pedido)
        except AlternativaExistenteError as e:
            print(f"  Nota: {e}")
            print("  Es processarà com a enviament normal (alternativa registrada).")
            mode, codis_cancelats = "enviado_normal", []
        except RoturaInconsistentError as e:
            print(f"ERROR: {e}", file=sys.stderr)
            return 1

        # --- 3. Dades de seguiment (obligatori per enviado_normal i rotura_parcial) ---
        transportista: str = ""
        tracking: str = ""
        tracking_url: str = ""
        transportista_id: int | None = None

        if mode in ("enviado_normal", "rotura_parcial"):
            datos = vc.obtener_seguimiento_venta(sesion_vo, cli_vo, venta)
            if not datos:
                estado_almacen = _almacen_estado_txt(sesion_vo, cli_vo, codigo_pedido)
                print("ERROR: sense dades de seguiment al CRM — "
                      f"el pedido no té enviament registrat. {estado_almacen}",
                      file=sys.stderr)
                return 1
            transportista_id = datos.get("transportista_id")
            tracking = datos["num_seguimiento"]
            transportista = (_TRANSPORTISTA_EC.get(transportista_id, "")
                              if transportista_id else "")
            if not transportista:
                if dry_run:
                    transportista = f"(desconegut id={transportista_id})"
                else:
                    transportista = input(
                        f"Transportista desconegut (id={transportista_id}). "
                        "Introdueix el nom (p.ex. DHL, Correos): ").strip()
                    if not transportista:
                        print("ERROR: cal indicar el nom del transportista.",
                              file=sys.stderr)
                        return 1
            tracking_url = (ec.tracking_url_per_id(transportista_id, tracking)
                            if transportista_id
                            else ec.tracking_url_per_transportista(transportista, tracking))

        # --- 4. Ecooparts: cercar pedido (omple extra["piezas"] via ?pag=vpe) ---
        print(f"Buscant pedido {codigo_pedido} a Ecooparts...")
        try:
            pedido_ec = ec.buscar_pedido(sesion_ec, cli_ec, codigo_pedido)
        except ec.SinCredencialesEcoopartsError as e:
            print(f"\n⚠ {e}")
            print("  Usa set_Credenciales_Ecooparts.bat per configurar-les.")
            return 1
        except ec.PedidoEcoopartsNoEncontradoError as e:
            print(f"ERROR: {e}", file=sys.stderr)
            return 1
        except ec.EcoopartsError as e:
            print(f"ERROR: {e}", file=sys.stderr)
            return 1

        # --- 5. Validar estat ---
        estat_nom = ec.NOMS_ESTAT.get(pedido_ec.idestado, str(pedido_ec.idestado))
        if pedido_ec.idestado == ec.ESTAT_ENVIAT:
            print(f"El pedido {codigo_pedido} ja està marcat com a Enviat a "
                  "Ecooparts. No cal fer res.")
            return 0
        if pedido_ec.idestado != ec.ESTAT_PAGAT:
            print(
                f"ERROR: el pedido {codigo_pedido} té estat {estat_nom!r} "
                f"(idestado={pedido_ec.idestado}) — "
                "només es pot processar si està en estat Pagado (2).",
                file=sys.stderr)
            return 1

        # --- 6. Rotura: resolver codi → id_producto → idvend ---
        piezas_ec: dict[str, str] = pedido_ec.extra.get("piezas") or {}
        idvend_per_codi: dict[str, str] = {}
        if mode in ("rotura_total", "rotura_parcial"):
            codis_sense_id = [c for c in codis_cancelats if c not in piezas_ec]
            if codis_sense_id:
                print(
                    f"ERROR: no s'ha trobat id_producto a Ecooparts per: "
                    f"{', '.join(codis_sense_id)}\n"
                    "  Verifica que ?pag=vpe té les dades del pedido.",
                    file=sys.stderr)
                return 1
            for codi in codis_cancelats:
                try:
                    idvend_per_codi[codi] = ec.obtener_idvend(
                        sesion_ec, cli_ec, pedido_ec.codigo_pedido, piezas_ec[codi])
                except ec.EcoopartsError as e:
                    print(f"ERROR obtenint idvend per {codi}: {e}", file=sys.stderr)
                    return 1

        # --- 7. Resum ---
        print(f"\n  Mode            : {mode}")
        print(f"  Pedido EP       : {codigo_pedido}")
        print(f"  idpedido        : {pedido_ec.idpedido}")
        print(f"  Empresa         : {pedido_ec.empresa}")
        print(f"  Estat actual    : {estat_nom}")
        if codis_cancelats:
            print(f"  Peces cancel·lar: {', '.join(codis_cancelats)}")
        if transportista:
            print(f"  Transportista   : {transportista}")
            print(f"  Nº seguiment    : {tracking}")
            if tracking_url:
                print(f"  URL seguiment   : {tracking_url}")

        # --- 8. Dry-run ---
        _vpe: ec.VpeInfo | None = pedido_ec.extra.get("vpe")
        _trans_actual = _vpe.transportista if _vpe else ""
        _track_actual = _vpe.tracking if _vpe else ""

        if dry_run:
            for codi in codis_cancelats:
                ec.marcar_rotura_stock(
                    sesion_ec, cli_ec, pedido_ec.idpedido,
                    piezas_ec[codi], idvend_per_codi[codi], dry_run=True)
            if mode == "rotura_total":
                ec.marcar_sin_transporte(
                    sesion_ec, cli_ec, pedido_ec.idpedido,
                    pedido_ec.idestado,
                    transportista_actual=_trans_actual,
                    tracking_actual=_track_actual,
                    dry_run=True)
            if mode == "enviado_normal":
                print("[--dry-run] primer es pujaria la factura de VO "
                      "si el pedido encara no en té, i després l'enviament:")
            if mode in ("enviado_normal", "rotura_parcial"):
                ec.marcar_enviado(sesion_ec, cli_ec, pedido_ec.idpedido,
                                   transportista, tracking,
                                   tracking_url=tracking_url, dry_run=True)
            return 0

        # --- 9. Confirmació explícita (mai sense) ---
        if mode in ("rotura_total", "rotura_parcial"):
            prompt = (f"\n¿{mode.upper()} per {codigo_pedido} "
                      f"(cancel·lar {len(codis_cancelats)} peces)? "
                      "Escriu SI per confirmar: ")
        else:
            extra = " (primer pujant-ne la factura de VO)" if mode == "enviado_normal" else ""
            prompt = (f"\n¿Marcar el pedido {codigo_pedido} como ENVIADO en Ecooparts{extra}? "
                      f"(transportista={transportista}, n={tracking}) "
                      "Escriu SI per confirmar: ")
        if input(prompt).strip().upper() != "SI":
            print("Cancel·lat, no s'ha escrit res.")
            return 1

        # --- 10. Execució ---
        if mode in ("rotura_total", "rotura_parcial"):
            peces_ok: list[str] = []
            peces_err: list[str] = []
            for codi in codis_cancelats:
                try:
                    ec.marcar_rotura_stock(
                        sesion_ec, cli_ec, pedido_ec.idpedido,
                        piezas_ec[codi], idvend_per_codi[codi])
                    print(f"  ✔ Peça {codi} cancel·lada")
                    peces_ok.append(codi)
                except ec.RoturaStockError as e:
                    print(f"  ⚠ ERROR cancel·lant {codi}: {e}")
                    peces_err.append(codi)

            if peces_err:
                _audit_log({
                    "accio": mode, "pedido": codigo_pedido,
                    "peces_ok": peces_ok, "peces_err": peces_err,
                    "resultat": "ERROR_PARCIAL",
                })
                print(f"ERROR: {len(peces_err)} peces no cancel·lades: "
                      f"{', '.join(peces_err)}. Revisar manualment.",
                      file=sys.stderr)
                return 1

            if mode == "rotura_total":
                ec.marcar_sin_transporte(
                    sesion_ec, cli_ec, pedido_ec.idpedido,
                    pedido_ec.idestado,
                    transportista_actual=_trans_actual,
                    tracking_actual=_track_actual)
            else:  # rotura_parcial
                try:
                    ec.marcar_enviado(sesion_ec, cli_ec, pedido_ec.idpedido,
                                       transportista, tracking, tracking_url=tracking_url)
                except ec.EcoopartsError as e:
                    _audit_log({
                        "accio": mode, "pedido": codigo_pedido,
                        "peces_ok": peces_ok, "resultat": "ERROR_TRANSPORT",
                        "error": str(e),
                    })
                    print(f"ERROR marcant enviament parcial: {e}", file=sys.stderr)
                    return 1

            _audit_log({
                "accio": mode, "pedido": codigo_pedido,
                "peces_ok": peces_ok, "resultat": "OK",
            })
            verb = "total" if mode == "rotura_total" else "parcial"
            print(f"\n✔ Rotura de stock {verb} processada per {codigo_pedido}.")
            return 0

        else:  # enviado_normal
            # PRIMER la factura i DESPRÉS el seguiment (en un Enviado, pujar-la
            # desfaria l'enviament). Si la factura falla, l'enviament continua.
            msg_factura, factura_pujada = _subir_factura_antes_envio(
                sesion_ec, cli_ec, sesion_vo, cli_vo, codigo_pedido, pedido_ec.idpedido)
            print(f"  Factura: {msg_factura}")
            try:
                ec.marcar_enviado(sesion_ec, cli_ec, pedido_ec.idpedido,
                                   transportista, tracking, tracking_url=tracking_url)
            except ec.EcoopartsError as e:
                print(f"ERROR: {e}", file=sys.stderr)
                return 1
            print(f"\n✔ Pedido {codigo_pedido} marcat com a enviat a Ecooparts.")
            avis = _comprovar_final(sesion_ec, cli_ec, pedido_ec.idpedido,
                                    tracking, factura_pujada)
            if avis:
                print(f"  {avis}", file=sys.stderr)
            return 0

    print(f"\n✔ Pedido {codigo_pedido} marcat com a enviat a Ecooparts.")
    return 0


@dataclass
class _Clasif:
    codigo_pedido: str
    pedido_ec: ec.PedidoEcooparts | None = None
    mode: str = ""
    codis_cancelats: list = field(default_factory=list)
    piezas_ec: dict = field(default_factory=dict)
    idvend_per_codi: dict = field(default_factory=dict)
    transportista: str = ""
    tracking: str = ""
    tracking_url: str = ""
    transportista_id: int | None = None
    aviso: str = ""
    error: str = ""


def _clasificar_ec(sesion_vo: vc.SesionVO, cli_vo: httpx.Client,
                   sesion_ec: ec.SesionEcooparts, cli_ec,
                   ped_base: ec.PedidoEcooparts) -> _Clasif:
    """Classifica UN pedido Pagado d'Ecooparts (enviament, rotura o revisar).
    Mai escriu res. Extret de cmd_procesar_pendientes_ecooparts (03/11/2026)
    perquè l'app VOTools decideixi exactament igual que la consola."""
    cp = ped_base.codigo_pedido
    try:
        # 1. Venta VO
        try:
            data_vo = vc.buscar_ventas_por_pedido(sesion_vo, cli_vo, cp)
            ventas_vo = vc.lista_desde_respuesta(data_vo)
        except Exception as e:  # noqa: BLE001
            return _Clasif(cp, mode="fallo", error=f"CRM: {e}")
        if not ventas_vo:
            return _Clasif(cp, mode="avisar", aviso="no trobada al CRM")
        venta = ventas_vo[0]

        # 2. Mode
        try:
            mode, codis_cancelats = _decidir_mode_ecooparts(sesion_vo, cli_vo, venta, cp)
        except AlternativaExistenteError as e:
            return _Clasif(cp, mode="avisar", aviso=f"alternativa existent — {e}")
        except RoturaInconsistentError as e:
            return _Clasif(cp, mode="avisar", aviso=f"dades inconsistents — {e}")

        # 3. VPE
        ped = ped_base
        try:
            vpe = ec.obtener_piezas_vpe(sesion_ec, cli_ec, ped.idpedido)
            ped.extra["piezas"] = vpe.piezas
            ped.extra["vpe"] = vpe
        except Exception:  # noqa: BLE001
            pass
        piezas_ec = ped.extra.get("piezas") or {}

        # 4. Tracking
        transportista = tracking = tracking_url = ""
        transportista_id: int | None = None
        if mode in ("enviado_normal", "rotura_parcial"):
            datos = vc.obtener_seguimiento_venta(sesion_vo, cli_vo, venta)
            if not datos:
                estado_almacen = _almacen_estado_txt(sesion_vo, cli_vo, cp)
                return _Clasif(cp, mode="avisar",
                               aviso=f"sense seguiment al CRM — {estado_almacen}")
            transportista_id = datos.get("transportista_id")
            tracking = datos["num_seguimiento"]
            transportista = (_TRANSPORTISTA_EC.get(transportista_id, "")
                             if transportista_id else "")
            if not transportista:
                return _Clasif(cp, mode="avisar",
                               aviso=f"transportista desconegut (id={transportista_id})")
            tracking_url = (ec.tracking_url_per_id(transportista_id, tracking)
                            if transportista_id
                            else ec.tracking_url_per_transportista(transportista, tracking))

        # 5. idvend per rotures
        idvend_per_codi: dict[str, str] = {}
        if mode in ("rotura_total", "rotura_parcial"):
            codis_sense_id = [c for c in codis_cancelats if c not in piezas_ec]
            if codis_sense_id:
                return _Clasif(cp, mode="avisar",
                               aviso=f"sense id_producto a VPE: {', '.join(codis_sense_id)}")
            for codi in codis_cancelats:
                try:
                    idvend_per_codi[codi] = ec.obtener_idvend(
                        sesion_ec, cli_ec, cp, piezas_ec[codi])
                except ec.EcoopartsError as e:
                    return _Clasif(cp, mode="fallo", error=f"idvend error per {codi}: {e}")

        return _Clasif(
            codigo_pedido=cp, pedido_ec=ped, mode=mode,
            codis_cancelats=codis_cancelats, piezas_ec=piezas_ec,
            idvend_per_codi=idvend_per_codi, transportista=transportista,
            tracking=tracking, tracking_url=tracking_url,
            transportista_id=transportista_id,
        )
    except Exception as e:  # noqa: BLE001
        return _Clasif(cp, mode="fallo", error=str(e))


def _ejecutar_envio_ec(sesion_ec: ec.SesionEcooparts, cli_ec,
                       sesion_vo: vc.SesionVO, cli_vo: httpx.Client,
                       c: _Clasif, *, origen: str = "") -> tuple[str, str]:
    """Executa UN enviament JA CONFIRMAT (enviado_normal o rotura_parcial).

    Ordre garantit: a la rotura parcial, primer es cancel·len les peces; al normal,
    PRIMER la factura i DESPRÉS el seguiment (mai a les cancel·lacions ni a la
    parcial: aquestes no són enviado_normal). Audita OK/ERROR. Retorna
    (msg_factura, avís_final); llença si l'enviament falla.
    Extret de cmd_procesar_pendientes_ecooparts (03/11/2026) per compartir-lo
    amb l'app VOTools."""
    extra = {"origen": origen} if origen else {}
    try:
        if c.mode == "rotura_parcial":
            for codi in c.codis_cancelats:
                ec.marcar_rotura_stock(
                    sesion_ec, cli_ec, c.pedido_ec.idpedido,
                    c.piezas_ec[codi], c.idvend_per_codi[codi])
        msg_factura, factura_pujada = "", False
        if c.mode == "enviado_normal":
            # PRIMER la factura, DESPRÉS el seguiment.
            msg_factura, factura_pujada = _subir_factura_antes_envio(
                sesion_ec, cli_ec, sesion_vo, cli_vo,
                c.codigo_pedido, c.pedido_ec.idpedido)
        ec.marcar_enviado(sesion_ec, cli_ec, c.pedido_ec.idpedido,
                           c.transportista, c.tracking,
                           tracking_url=c.tracking_url)
        _audit_log({"accio": c.mode, "pedido": c.codigo_pedido, "resultat": "OK", **extra})
    except Exception as e:  # noqa: BLE001
        _audit_log({"accio": c.mode, "pedido": c.codigo_pedido,
                    "resultat": "ERROR", "error": str(e), **extra})
        raise
    avis = ""
    if c.mode == "enviado_normal":
        avis = _comprovar_final(sesion_ec, cli_ec, c.pedido_ec.idpedido,
                                c.tracking, factura_pujada)
    return msg_factura, avis


def _ejecutar_rotura_total_ec(sesion_ec: ec.SesionEcooparts, cli_ec, c: _Clasif,
                              *, origen: str = "") -> list[tuple[str, str]]:
    """Executa UNA rotura total JA CONFIRMADA (IRREVERSIBLE): cancel·la cada peça i,
    si totes han anat bé, deixa el pedido sense transport. Audita. Retorna les
    peces amb error [(codi, motiu)] — buida si tot OK; llença si falla la resta.
    Extret de cmd_procesar_pendientes_ecooparts (03/11/2026)."""
    extra = {"origen": origen} if origen else {}
    try:
        peces_ok: list[str] = []
        peces_err: list[tuple[str, str]] = []
        for codi in c.codis_cancelats:
            try:
                ec.marcar_rotura_stock(
                    sesion_ec, cli_ec, c.pedido_ec.idpedido,
                    c.piezas_ec[codi], c.idvend_per_codi[codi])
                peces_ok.append(codi)
            except ec.RoturaStockError as e:
                peces_err.append((codi, str(e)))
        if peces_err:
            _audit_log({"accio": "rotura_total", "pedido": c.codigo_pedido,
                        "peces_ok": peces_ok, "peces_err": [codi for codi, _ in peces_err],
                        "resultat": "ERROR_PARCIAL", **extra})
            return peces_err
        _vpe = c.pedido_ec.extra.get("vpe")
        ec.marcar_sin_transporte(
            sesion_ec, cli_ec, c.pedido_ec.idpedido, c.pedido_ec.idestado,
            transportista_actual=_vpe.transportista if _vpe else "",
            tracking_actual=_vpe.tracking if _vpe else "")
        _audit_log({"accio": "rotura_total", "pedido": c.codigo_pedido,
                    "peces_ok": peces_ok, "resultat": "OK", **extra})
        return []
    except Exception as e:  # noqa: BLE001
        _audit_log({"accio": "rotura_total", "pedido": c.codigo_pedido,
                    "resultat": "ERROR", "error": str(e), **extra})
        raise


def _dry_run_ec(sesion_ec: ec.SesionEcooparts, cli_ec, c: _Clasif) -> None:
    """Imprimeix el que es faria amb UN pedido classificat, sense escriure res."""
    if c.mode in ("rotura_parcial", "rotura_total"):
        for codi in c.codis_cancelats:
            ec.marcar_rotura_stock(
                sesion_ec, cli_ec, c.pedido_ec.idpedido,
                c.piezas_ec[codi], c.idvend_per_codi[codi], dry_run=True)
    if c.mode == "rotura_total":
        _vpe = c.pedido_ec.extra.get("vpe")
        ec.marcar_sin_transporte(
            sesion_ec, cli_ec, c.pedido_ec.idpedido, c.pedido_ec.idestado,
            transportista_actual=_vpe.transportista if _vpe else "",
            tracking_actual=_vpe.tracking if _vpe else "", dry_run=True)
        return
    if c.mode == "enviado_normal":
        print("[--dry-run]   primer pujaria la factura de VO si no en té; "
              "després:")
    ec.marcar_enviado(sesion_ec, cli_ec, c.pedido_ec.idpedido,
                       c.transportista, c.tracking,
                       tracking_url=c.tracking_url, dry_run=True)


def cmd_procesar_pendientes_ecooparts(dry_run: bool) -> int:
    sesion_vo = vc.SesionVO()
    sesion_ec = ec.SesionEcooparts()

    with httpx.Client(timeout=60.0) as cli_vo, ec.make_client(timeout=60.0) as cli_ec:

        # --- 1. Llistar pendents ---
        print("Obtenint pedidos en estat Pagado a Ecooparts...")
        try:
            pendents = ec.listar_pedidos_pagados(sesion_ec, cli_ec)
        except ec.SinCredencialesEcoopartsError as e:
            print(f"\n⚠ {e}")
            return 1
        except ec.EcoopartsError as e:
            print(f"ERROR: {e}", file=sys.stderr)
            return 1

        if not pendents:
            print("Cap pedido en estat Pagado. Res a processar.")
            return 0
        print(f"  {len(pendents)} pedido(s) en estat Pagado.")

        # --- 2. Classificar (sense escriure) ---
        print("Classificant (consulta CRM + Ecooparts VPE)...")
        clasifs: list[_Clasif] = []

        for i, ped_base in enumerate(pendents, 1):
            cp = ped_base.codigo_pedido
            print(f"  [{i}/{len(pendents)}] {cp:<22} {ped_base.empresa[:25]}...", end="\r")
            clasifs.append(_clasificar_ec(sesion_vo, cli_vo, sesion_ec, cli_ec, ped_base))

        print(" " * 70, end="\r")

        # --- 3. Mostrar ---
        envios  = [c for c in clasifs if c.mode in ("enviado_normal", "rotura_parcial")]
        roturas = [c for c in clasifs if c.mode == "rotura_total"]
        a_avisar = [c for c in clasifs if c.mode == "avisar"]
        fallos_cl = [c for c in clasifs if c.mode == "fallo"]

        if envios:
            print(f"\nENVIAMENTS ({len(envios)}):")
            for c in envios:
                extra = (f"  [rotura_parcial → cancel·la {', '.join(c.codis_cancelats)}]"
                         if c.mode == "rotura_parcial" else "")
                print(f"  {c.codigo_pedido:<22} {c.transportista:<12} {c.tracking}{extra}")

        if roturas:
            print(f"\nROTURES DE STOCK ({len(roturas)}):")
            for c in roturas:
                print(f"  {c.codigo_pedido:<22} TOTAL → peces: {', '.join(c.codis_cancelats)}")

        if a_avisar:
            print(f"\nREVISAR MANUALMENT ({len(a_avisar)}):")
            for c in a_avisar:
                print(f"  {c.codigo_pedido:<22} {c.aviso}")

        if fallos_cl:
            print(f"\nFALLOS EN CLASSIFICACIÓ ({len(fallos_cl)}):", file=sys.stderr)
            for c in fallos_cl:
                print(f"  {c.codigo_pedido:<22} {c.error}", file=sys.stderr)

        if not envios and not roturas:
            print("\nRes a processar.")
            return 0

        # --- 4. Dry-run ---
        if dry_run:
            print("\n--- DRY-RUN ---")
            for c in envios + roturas:
                _dry_run_ec(sesion_ec, cli_ec, c)
            return 0

        # --- 5. Dos "SI" ---
        lot_envios_ok = False
        lot_roturas_ok = False

        if envios:
            resp = input(f"\n¿Processar {len(envios)} enviament(s) en bloc "
                         "(als normals, primer la factura de VO i després l'enviament; "
                         "no a les cancel·lacions)? Escriu SI: ")
            lot_envios_ok = resp.strip().upper() == "SI"
            if not lot_envios_ok:
                print("  Lot d'enviaments omès.")

        if roturas:
            resp = input(
                f"\n¿Processar {len(roturas)} ROTURA(S) IRREVERSIBLE(S) en bloc? Escriu SI: ")
            lot_roturas_ok = resp.strip().upper() == "SI"
            if not lot_roturas_ok:
                print("  Lot de rotures omès.")

        # --- 6. Execució ---
        ok_envios: list[str] = []
        fallos_envios: list[str] = []
        ok_roturas: list[str] = []
        fallos_roturas: list[str] = []

        if lot_envios_ok:
            for c in envios:
                try:
                    msg_factura, avis = _ejecutar_envio_ec(
                        sesion_ec, cli_ec, sesion_vo, cli_vo, c)
                except Exception as e:  # noqa: BLE001
                    print(f"  ⚠ ERROR {c.codigo_pedido}: {e}", file=sys.stderr)
                    fallos_envios.append(c.codigo_pedido)
                    continue
                print(f"  ✔ {c.codigo_pedido} marcat com a enviat")
                ok_envios.append(c.codigo_pedido)
                if c.mode == "enviado_normal":
                    print(f"      factura: {msg_factura}")
                    if avis:
                        print(f"      {avis}", file=sys.stderr)

        if lot_roturas_ok:
            for c in roturas:
                try:
                    peces_err = _ejecutar_rotura_total_ec(sesion_ec, cli_ec, c)
                except Exception as e:  # noqa: BLE001
                    print(f"  ⚠ ERROR {c.codigo_pedido}: {e}", file=sys.stderr)
                    fallos_roturas.append(c.codigo_pedido)
                    continue
                if peces_err:
                    for codi, motiu in peces_err:
                        print(f"  ⚠ {c.codigo_pedido} peça {codi}: {motiu}", file=sys.stderr)
                    fallos_roturas.append(c.codigo_pedido)
                    continue
                print(f"  ✔ {c.codigo_pedido} rotura processada")
                ok_roturas.append(c.codigo_pedido)

        # --- 7. Resum ---
        om_env = len(envios)  - len(ok_envios)  - len(fallos_envios)
        om_rot = len(roturas) - len(ok_roturas) - len(fallos_roturas)
        print(f"\n{'=' * 52}")
        print(f"Enviaments : {len(ok_envios):>3} ok  {om_env:>3} omesos  {len(fallos_envios):>3} fallos")
        print(f"Rotures    : {len(ok_roturas):>3} ok  {om_rot:>3} omesos  {len(fallos_roturas):>3} fallos")
        if a_avisar:
            print(f"Revisar    : {len(a_avisar):>3} pedido(s) a gestionar manualment")
        return 0 if not (fallos_envios or fallos_roturas) else 1


# ---------------------------------------------------------------------------
# RicambiPro
# ---------------------------------------------------------------------------

# VO transportista_id → courierId RicambiPro (mateixa lògica que COURIER_MAP del client).
_COURIER_RP: dict[int, int] = rp.COURIER_MAP


@dataclass
class _ClasifRP:
    numero: int
    id_doc: int
    courier_id: int | None = None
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


def _clasificar_rp(sesion_vo: vc.SesionVO, cli_vo: httpx.Client,
                   ped: rp.PedidoRicambiPro) -> _ClasifRP:
    """Classifica un pedido pendent de RicambiPro contra el CRM. Només lectura.
    Extret de cmd_procesar_pendientes_ricambipro (03/11/2026) perquè l'app
    VOTools decideixi exactament igual que la consola."""
    n = ped.number
    try:
        data_vo = vc.buscar_ventas_por_pedido(sesion_vo, cli_vo, str(n))
        ventas_vo = vc.lista_desde_respuesta(data_vo)
    except Exception as e:  # noqa: BLE001
        return _ClasifRP(n, ped.id_doc, error=f"CRM error: {e}")

    if not ventas_vo:
        return _ClasifRP(n, ped.id_doc, aviso="no trobada al CRM")

    try:
        datos = vc.obtener_seguimiento_venta(sesion_vo, cli_vo, ventas_vo[0])
    except Exception as e:  # noqa: BLE001
        return _ClasifRP(n, ped.id_doc, error=f"CRM seguiment: {e}")

    if not datos:
        estado_almacen = _almacen_estado_txt(sesion_vo, cli_vo, str(n))
        return _ClasifRP(n, ped.id_doc, aviso=f"sense seguiment al CRM — {estado_almacen}")

    transportista_id = datos.get("transportista_id")
    tracking = datos["num_seguimiento"]
    courier_id = _COURIER_RP.get(transportista_id) if transportista_id else None

    if not courier_id:
        return _ClasifRP(n, ped.id_doc,
                         aviso=f"transportista desconegut (VO id={transportista_id})")

    return _ClasifRP(n, ped.id_doc, courier_id=courier_id, tracking=tracking,
                     transportista_id=transportista_id)


def cmd_marcar_enviado_ricambipro(numero_str: str, dry_run: bool) -> int:
    """Marca un pedido com a enviat a RicambiPro.
    `numero_str` és el número de pedido RicambiPro (camp "number" del DataTables)."""
    try:
        numero = int(numero_str)
    except ValueError:
        print(f"ERROR: número de pedido RicambiPro invàlid: {numero_str!r}",
              file=sys.stderr)
        return 1

    sesion_vo = vc.SesionVO()
    sesion_rp = rp.SesionRicambiPro()

    with httpx.Client(timeout=60.0) as cli_vo, rp.make_client(timeout=60.0) as cli_rp:

        # --- 1. CRM: cercar venda i seguiment ---
        print(f"Buscant al CRM per a {numero}...")
        try:
            data_vo = vc.buscar_ventas_por_pedido(sesion_vo, cli_vo, str(numero))
            ventas_vo = vc.lista_desde_respuesta(data_vo)
        except vc.SinCredencialesVOError as e:
            print(f"\n⚠ {e}", file=sys.stderr)
            return 1
        except Exception as e:  # noqa: BLE001
            print(f"ERROR al cercar al CRM: {e}", file=sys.stderr)
            return 1

        if not ventas_vo:
            print(f"ERROR: no s'ha trobat cap venda al CRM per a {numero}.",
                  file=sys.stderr)
            return 1

        venta = ventas_vo[0]
        datos = vc.obtener_seguimiento_venta(sesion_vo, cli_vo, venta)
        if not datos:
            estado_almacen = _almacen_estado_txt(sesion_vo, cli_vo, str(numero))
            print("ERROR: sense dades de seguiment al CRM — pedido sense enviament "
                  f"registrat. {estado_almacen}", file=sys.stderr)
            return 1

        transportista_id = datos.get("transportista_id")
        tracking = datos["num_seguimiento"]
        courier_id = _COURIER_RP.get(transportista_id) if transportista_id else None

        if not courier_id:
            if dry_run:
                courier_id = 0
                print(f"  (transportista desconegut id={transportista_id} — "
                      "courierId=0 en dry-run)")
            else:
                courier_id_str = input(
                    f"Transportista desconegut (VO id={transportista_id}). "
                    "Introdueix el courierId RicambiPro (597=DHL, 598=Schenker): ").strip()
                try:
                    courier_id = int(courier_id_str)
                except ValueError:
                    print("ERROR: courierId invàlid.", file=sys.stderr)
                    return 1

        # --- 2. RicambiPro: cercar pedido ---
        print(f"Buscant pedido {numero} a RicambiPro...")
        try:
            pedido_rp = rp.buscar_pedido(sesion_rp, cli_rp, str(numero))
        except rp.SinCredencialesRicambiProError as e:
            print(f"\n⚠ {e}")
            print("  Usa set_Credenciales_Ricambipro.bat per configurar-les.")
            return 1
        except rp.PedidoRicambiProNoEncontradoError as e:
            print(f"ERROR: {e}", file=sys.stderr)
            return 1
        except rp.RicambiProError as e:
            print(f"ERROR: {e}", file=sys.stderr)
            return 1

        # --- 3. Validar estat ---
        if pedido_rp.is_shipped:
            print(f"El pedido {numero} ja és isShipped=True a RicambiPro. No cal fer res.")
            return 0
        if pedido_rp.is_cancelled:
            print(f"ERROR: el pedido {numero} és isCancelled=True a RicambiPro.",
                  file=sys.stderr)
            return 1
        if not pedido_rp.is_pendent:
            print(f"ERROR: el pedido {numero} no és pendent "
                  f"(isPaid={pedido_rp.is_paid}, isAccepted={pedido_rp.is_accepted}).",
                  file=sys.stderr)
            return 1

        # --- 4. Resum ---
        print(f"\n  Pedido RicambiPro : {numero}")
        print(f"  id_doc            : {pedido_rp.id_doc}")
        print(f"  courierId         : {courier_id}")
        print(f"  Tracking          : {tracking}")

        # --- 5. Dry-run ---
        if dry_run:
            rp.marcar_enviado(sesion_rp, cli_rp, pedido_rp.id_doc,
                              courier_id, tracking, dry_run=True)
            return 0

        # --- 6. Confirmació explícita ---
        resp = input(
            f"\n¿Marcar el pedido {numero} com a enviat a RicambiPro? "
            f"(courierId={courier_id}, tracking={tracking}) "
            "Escriu SI per confirmar: ")
        if resp.strip().upper() != "SI":
            print("Cancel·lat.")
            return 1

        # --- 7. Execució ---
        try:
            rp.marcar_enviado(sesion_rp, cli_rp, pedido_rp.id_doc,
                              courier_id, tracking)
        except rp.RicambiProError as e:
            _audit_log({"accio": "marcar_enviado_ricambipro", "pedido": str(numero),
                        "resultat": "ERROR", "error": str(e)})
            print(f"ERROR: {e}", file=sys.stderr)
            return 1

        _audit_log({"accio": "marcar_enviado_ricambipro", "pedido": str(numero),
                    "courier_id": courier_id, "tracking": tracking, "resultat": "OK"})
        print(f"\n✔ Pedido {numero} marcat com a enviat a RicambiPro.")
        return 0


def cmd_procesar_pendientes_ricambipro(dry_run: bool) -> int:
    """Classifica i processa en bloc tots els pedidos pendents a RicambiPro."""
    sesion_vo = vc.SesionVO()
    sesion_rp = rp.SesionRicambiPro()

    with httpx.Client(timeout=60.0) as cli_vo, rp.make_client(timeout=60.0) as cli_rp:

        # --- 1. Llistar pendents ---
        print("Obtenint pedidos pendents a RicambiPro...")
        try:
            pendents = rp.listar_pedidos_pendents(sesion_rp, cli_rp)
        except rp.SinCredencialesRicambiProError as e:
            print(f"\n⚠ {e}")
            return 1
        except rp.RicambiProError as e:
            print(f"ERROR: {e}", file=sys.stderr)
            return 1

        if not pendents:
            print("Cap pedido pendent a RicambiPro. Res a processar.")
            return 0
        print(f"  {len(pendents)} pedido(s) pendent(s).")

        # --- 2. Classificar ---
        print("Classificant (consulta CRM)...")
        clasifs: list[_ClasifRP] = []

        for i, ped in enumerate(pendents, 1):
            print(f"  [{i}/{len(pendents)}] {ped.number}", end="\r")
            clasifs.append(_clasificar_rp(sesion_vo, cli_vo, ped))

        print(" " * 60, end="\r")

        # --- 3. Mostrar ---
        a_enviar = [c for c in clasifs if c.mode == "ok"]
        a_avisar = [c for c in clasifs if c.mode == "avisar"]
        fallos_cl = [c for c in clasifs if c.mode == "fallo"]

        if a_enviar:
            print(f"\nENVIAMENTS ({len(a_enviar)}):")
            for c in a_enviar:
                print(f"  {c.numero:<12} courierId={c.courier_id}  tracking={c.tracking}")

        if a_avisar:
            print(f"\nREVISAR MANUALMENT ({len(a_avisar)}):")
            for c in a_avisar:
                print(f"  {c.numero:<12} {c.aviso}")

        if fallos_cl:
            print(f"\nFALLOS EN CLASSIFICACIÓ ({len(fallos_cl)}):", file=sys.stderr)
            for c in fallos_cl:
                print(f"  {c.numero:<12} {c.error}", file=sys.stderr)

        if not a_enviar:
            print("\nRes a processar.")
            return 0

        # --- 4. Dry-run ---
        if dry_run:
            print(f"\n[--dry-run] {len(a_enviar)} POST(s) que s'enviarien:")
            for c in a_enviar:
                rp.marcar_enviado(sesion_rp, cli_rp, c.id_doc,
                                  c.courier_id, c.tracking, dry_run=True)
            return 0

        # --- 5. Un sol "SI" per al lot ---
        resp = input(
            f"\n¿Marcar {len(a_enviar)} pedido(s) com a enviats a RicambiPro? "
            "Escriu SI per confirmar: ")
        if resp.strip().upper() != "SI":
            print("Cancel·lat, no s'ha escrit res.")
            return 1

        # --- 6. Execució ---
        ok: list[int] = []
        fallos: list[int] = []

        for c in a_enviar:
            try:
                rp.marcar_enviado(sesion_rp, cli_rp, c.id_doc,
                                  c.courier_id, c.tracking)
                _audit_log({"accio": "marcar_enviado_ricambipro", "pedido": str(c.numero),
                            "courier_id": c.courier_id, "tracking": c.tracking,
                            "resultat": "OK"})
                print(f"  ✔ {c.numero} marcat com a enviat")
                ok.append(c.numero)
            except Exception as e:  # noqa: BLE001
                _audit_log({"accio": "marcar_enviado_ricambipro", "pedido": str(c.numero),
                            "resultat": "ERROR", "error": str(e)})
                print(f"  ⚠ ERROR {c.numero}: {e}", file=sys.stderr)
                fallos.append(c.numero)

        # --- 7. Resum ---
        omesos = len(a_enviar) - len(ok) - len(fallos)
        print(f"\n{'=' * 48}")
        print(f"Enviaments : {len(ok):>3} ok  {omesos:>3} omesos  {len(fallos):>3} fallos")
        if a_avisar:
            print(f"Revisar    : {len(a_avisar):>3} pedido(s) a gestionar manualment")
        return 0 if not fallos else 1


def run(codigo_pedido: str, plataforma: str, *,
        casse_id_arg: str | None = None, dry_run: bool = False) -> int:
    """Dispatcher genèric: crida el cmd corresponent per `plataforma`."""
    if plataforma == "ecooparts":
        return cmd_marcar_enviado_ecooparts(codigo_pedido, dry_run=dry_run)
    if plataforma == "opisto":
        return cmd_marcar_enviado(codigo_pedido, casse_id_arg=casse_id_arg, dry_run=dry_run)
    if plataforma == "ricambipro":
        return cmd_marcar_enviado_ricambipro(codigo_pedido, dry_run=dry_run)
    if plataforma == "francecasse":
        from src.flujos.marcar_enviado_francecasse import cmd_marcar_enviado_francecasse
        return cmd_marcar_enviado_francecasse(codigo_pedido, dry_run=dry_run)
    print(f"ERROR: plataforma desconeguda {plataforma!r}", file=sys.stderr)
    return 1
