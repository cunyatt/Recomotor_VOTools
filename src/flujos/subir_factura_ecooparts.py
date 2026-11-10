"""Flux: pujar a Ecooparts la factura dels pedidos ENVIADOS que encara no en tenen,
CONSERVANT l'enviament.

Descobert 27/10/2026: a Ecooparts, pujar la factura d'un pedido Enviado el torna a
Pagado i n'esborra transportista, seguiment i URL. Reparar-ho amb "tornar a marcar
Enviado" recupera l'estat i conserva la factura. Per això, per a cada pedido:

  1. Comprova si ja té factura (ec.tiene_factura) → si sí, s'omet.
  2. Desa el transportista, el seguiment i l'URL actuals (llegits d'Ecooparts) i
     els anota a l'auditoria ABANS de tocar res.
  3. Descarrega el PDF de VO (abans de tocar Ecooparts) i el puja.
  4. Confirma que la factura hi és i torna a posar transportista, seguiment, URL i
     a marcar-lo Enviado; verifica Enviado + mateix seguiment + factura.

GARANTIA: passi el que passi després de pujar, es comprova l'estat i, si el pedido
ha tornat a Pagado, es restaura. Si NO es pot restaurar, el lot s'ATURA al moment i
mostra les dades desades per restaurar-lo a mà. Si 3 pedidos seguits fallen, també
s'atura (no es continua picant contra un problema sistemàtic).

Atenció: no es sap si Ecooparts torna a enviar l'email d'enviament al client en
tornar a marcar el pedido com a Enviado.
"""
from __future__ import annotations

import sys
import time
from dataclasses import dataclass

import httpx

import src.crm.vo_client as vc
import recomotor_conectors.marketplaces.ecooparts.client as ec
from src.flujos.marcar_enviado import _audit_log

_LIMITE_DEFECTO = 20        # pedidos Enviado (els més recents) a revisar per defecte
_LIMITE_MAXIM = 2000        # topall per "tots" (--limite 0): una sola pàgina de la graella
_FALLOS_SEGUITS_MAX = 3     # aturar el lot si fallen tants pedidos seguits


class PostPujadaError(RuntimeError):
    """La factura s'ha pogut pujar però el pedido NO ha pogut tornar a Enviado:
    pot haver quedat a Pagado sense transportista/seguiment. Cal aturar i restaurar."""


@dataclass
class _ClasifFactura:
    codigo: str
    idpedido: str
    factura_id: str = ""
    nombre_pdf: str = ""
    # Dades d'enviament actuals d'Ecooparts, desades per restaurar-les:
    transportista: str = ""
    tracking: str = ""
    tracking_url: str = ""
    aviso: str = ""
    error: str = ""

    @property
    def mode(self) -> str:
        if self.error:
            return "fallo"
        if self.aviso:
            return "avisar"
        return "a_pujar"


def _clasificar_en_vo(sesion_vo: vc.SesionVO, cli_vo: httpx.Client,
                      codigo: str, idpedido: str) -> _ClasifFactura:
    """Troba la factura a VO per `codigo_pedido` exacte. Mai escriu res."""
    c = _ClasifFactura(codigo=codigo, idpedido=idpedido)
    try:
        ventas = vc.lista_desde_respuesta(
            vc.buscar_ventas_por_pedido(sesion_vo, cli_vo, codigo))
    except vc.SinCredencialesVOError:
        raise
    except Exception as e:  # noqa: BLE001
        c.error = f"CRM error: {e}"
        return c

    ventas = [v for v in ventas if str(v.get("codigo_pedido") or "").strip() == codigo]
    if not ventas:
        c.aviso = "no trobada al CRM (codigo_pedido exacte)"
        return c
    if len(ventas) > 1:
        c.aviso = f"{len(ventas)} ventes al CRM per a aquest pedido — revisar"
        return c
    venta = ventas[0]
    if vc.es_venta_cancelada(venta):
        c.aviso = "venda amb devolució al CRM"
        return c
    try:
        c.factura_id = vc.extraer_factura_id_de_venta(venta)
    except vc.VOFormatoInesperadoError:
        c.aviso = "la venda del CRM no té factura"
        return c
    codi_factura = vc.extraer_codigo_factura(venta) or f"Factura_{c.factura_id}"
    c.nombre_pdf = codi_factura if codi_factura.lower().endswith(".pdf") else f"{codi_factura}.pdf"
    return c


def _clasificar(sesion_ec: ec.SesionEcooparts, cli_ec, sesion_vo: vc.SesionVO,
                cli_vo: httpx.Client, codigo: str, idpedido: str) -> _ClasifFactura:
    """Factura a VO + dades d'enviament actuals d'Ecooparts (per poder-les
    restaurar). Mai escriu res."""
    c = _clasificar_en_vo(sesion_vo, cli_vo, codigo, idpedido)
    if c.mode != "a_pujar":
        return c
    try:
        vpe = ec.obtener_piezas_vpe(sesion_ec, cli_ec, idpedido)
    except Exception as e:  # noqa: BLE001
        c.error = f"Ecooparts (detall): {e}"
        return c
    if vpe.idestado != str(ec.ESTAT_ENVIADO):
        c.aviso = f"el pedido no és Enviado a Ecooparts (idestado={vpe.idestado!r})"
        return c
    if not (vpe.transportista and vpe.tracking):
        c.aviso = ("sense transportista/seguiment a Ecooparts: no es podria restaurar "
                   "l'enviament després de pujar la factura")
        return c
    c.transportista, c.tracking, c.tracking_url = vpe.transportista, vpe.tracking, vpe.tracking_url
    return c


def _descargar_pdf_vo(sesion_vo: vc.SesionVO, cli_vo: httpx.Client,
                      factura_id: str) -> bytes:
    respuesta = vc.generar_pdf_factura(sesion_vo, cli_vo, factura_id)
    return vc.descargar_pdf(vc.extraer_url_pdf(respuesta))


def _restaurar_enviament(sesion_ec: ec.SesionEcooparts, cli_ec, c: _ClasifFactura) -> bool:
    """Deixa el pedido Enviado amb el seu transportista, seguiment i URL.
    Retorna True si ha hagut de tornar-lo a marcar, False si ja hi era (res a fer).
    Llença PostPujadaError si no ho aconsegueix."""
    ultim: Exception | None = None
    for intent in range(2):
        try:
            v = ec.obtener_piezas_vpe(sesion_ec, cli_ec, c.idpedido)
            if (v.idestado == str(ec.ESTAT_ENVIADO) and v.tracking == c.tracking
                    and v.transportista == c.transportista):
                return intent > 0
            ec.marcar_enviado(sesion_ec, cli_ec, c.idpedido, c.transportista,
                              c.tracking, tracking_url=c.tracking_url)
            v = ec.obtener_piezas_vpe(sesion_ec, cli_ec, c.idpedido)
            if v.idestado == str(ec.ESTAT_ENVIADO) and v.tracking == c.tracking:
                return True
            ultim = ec.EcoopartsError(
                f"després de marcar-lo consta idestado={v.idestado!r}, tracking={v.tracking!r}")
        except Exception as e:  # noqa: BLE001
            ultim = e
        time.sleep(1)
    raise PostPujadaError(
        f"{c.codigo} (idpedido {c.idpedido}) pot haver quedat a Pagado sense enviament. "
        f"Restaurar a mà: transportista={c.transportista!r} tracking={c.tracking!r} "
        f"url={c.tracking_url!r} -> Enviado. Motiu: {ultim}")


def _pujar_i_restaurar(sesion_ec: ec.SesionEcooparts, cli_ec, sesion_vo: vc.SesionVO,
                       cli_vo: httpx.Client, c: _ClasifFactura) -> int:
    """Passos 2-4 per a UN pedido. Retorna els bytes de la factura verificada.
    Si falla abans de tocar Ecooparts, llença l'error i no s'ha canviat res. Si falla
    després, el pedido es deixa Enviado igualment (o PostPujadaError si no es pot)."""
    # 2. Desa les dades d'enviament a l'auditoria ABANS de tocar res.
    _audit_log({"accio": "factura_ecooparts_prev", "pedido": c.codigo,
                "idpedido": c.idpedido, "transportista": c.transportista,
                "tracking": c.tracking, "tracking_url": c.tracking_url})

    # 3. El PDF de VO es descarrega abans de tocar Ecooparts.
    pdf = _descargar_pdf_vo(sesion_vo, cli_vo, c.factura_id)

    # Pujar i confirmar la factura. Qualsevol error s'aplaça fins haver comprovat
    # i, si cal, restaurat l'enviament (el servidor pot haver-lo desfet ja).
    error_pujada: Exception | None = None
    octets = 0
    try:
        octets = ec.subir_factura(sesion_ec, cli_ec, c.idpedido, c.codigo, pdf, c.nombre_pdf)
        if not ec.tiene_factura(sesion_ec, cli_ec, c.idpedido):
            raise ec.EcoopartsError("la factura no consta al detall després de pujar-la")
    except Exception as e:  # noqa: BLE001
        error_pujada = e

    # 4. Tornar a posar transportista, seguiment, URL i Enviado (i verificar-ho).
    _restaurar_enviament(sesion_ec, cli_ec, c)
    if error_pujada is not None:
        raise error_pujada
    if not ec.tiene_factura(sesion_ec, cli_ec, c.idpedido):
        raise ec.EcoopartsError("després de restaurar l'enviament la factura no consta al detall")
    return octets


def _subir(sesion_ec: ec.SesionEcooparts, cli_ec, sesion_vo: vc.SesionVO,
           cli_vo: httpx.Client, c: _ClasifFactura) -> int:
    """Descarrega el PDF de VO i el puja SENSE restaurar res. NOMÉS per a pedidos que
    encara NO estan Enviado (p.ex. abans d'enviar): en un Enviado, pujar la factura el
    torna a Pagado i n'esborra l'enviament — per a aquests, `_pujar_i_restaurar`."""
    pdf = _descargar_pdf_vo(sesion_vo, cli_vo, c.factura_id)
    return ec.subir_factura(sesion_ec, cli_ec, c.idpedido, c.codigo, pdf, c.nombre_pdf)


def _mostrar_pla(c: _ClasifFactura) -> None:
    print(f"  {c.codigo:<16} {c.nombre_pdf:<16} abans: {c.transportista} / {c.tracking}")


def _dry_run(sesion_ec, cli_ec, c: _ClasifFactura) -> None:
    ec.subir_factura(sesion_ec, cli_ec, c.idpedido, c.codigo,
                     b"%PDF-dry-run", c.nombre_pdf, dry_run=True)
    ec.marcar_enviado(sesion_ec, cli_ec, c.idpedido, c.transportista, c.tracking,
                      tracking_url=c.tracking_url, dry_run=True)


_AVIS_EMAIL = ("Atenció: cada pedido es torna a marcar com a Enviado després de pujar "
               "la factura; no es sap si Ecooparts torna a enviar l'email d'enviament.")


def cmd_subir_factura_ecooparts(codigo_ep: str, dry_run: bool) -> int:
    """Puja la factura d'UN pedido ENVIADO (codi EP) conservant l'enviament."""
    codigo_ep = codigo_ep.strip()
    sesion_vo = vc.SesionVO()
    sesion_ec = ec.SesionEcooparts()

    with httpx.Client(timeout=60.0) as cli_vo, ec.make_client(timeout=60.0) as cli_ec:
        try:
            pedido = ec.buscar_pedido(sesion_ec, cli_ec, codigo_ep)
            if pedido.idestado != ec.ESTAT_ENVIADO:
                print(f"ERROR: el pedido {codigo_ep} no és Enviado (idestado={pedido.idestado}). "
                      "Aquest procés és només per a pedidos Enviado.", file=sys.stderr)
                return 1
            if ec.tiene_factura(sesion_ec, cli_ec, pedido.idpedido):
                print(f"El pedido {codigo_ep} ja té factura a Ecooparts. No cal fer res.")
                return 0
        except ec.SinCredencialesEcoopartsError as e:
            print(f"\n⚠ {e}")
            return 1
        except (ec.EcoopartsError, ec.PedidoEcoopartsNoEncontradoError,
                ec.EcoopartsLoginError) as e:
            print(f"ERROR: {e}", file=sys.stderr)
            return 1

        print(f"Buscant la factura al CRM per a {codigo_ep}...")
        try:
            c = _clasificar(sesion_ec, cli_ec, sesion_vo, cli_vo, codigo_ep, pedido.idpedido)
        except vc.SinCredencialesVOError as e:
            print(f"\n⚠ {e}", file=sys.stderr)
            return 1
        if c.error or c.aviso:
            print(f"ERROR: {c.error or c.aviso}", file=sys.stderr)
            return 1

        print(f"\n  Pedido Ecooparts : {codigo_ep} (id {pedido.idpedido})")
        print(f"  Factura CRM      : {c.nombre_pdf}")
        print(f"  Enviament actual : {c.transportista} / {c.tracking} (es restaurarà)")
        if dry_run:
            _dry_run(sesion_ec, cli_ec, c)
            return 0

        print(f"\n{_AVIS_EMAIL}")
        resp = input(f"¿Pujar {c.nombre_pdf} al pedido {codigo_ep} i restaurar l'enviament? "
                     "Escriu SI per confirmar: ")
        if resp.strip().upper() != "SI":
            print("Cancel·lat.")
            return 1
        try:
            octets = _pujar_i_restaurar(sesion_ec, cli_ec, sesion_vo, cli_vo, c)
        except PostPujadaError as e:
            _audit_log({"accio": "subir_factura_ecooparts", "pedido": codigo_ep,
                        "resultat": "ERROR_SENSE_RESTAURAR", "error": str(e)})
            print(f"\n‼ {e}", file=sys.stderr)
            return 1
        except Exception as e:  # noqa: BLE001
            _audit_log({"accio": "subir_factura_ecooparts", "pedido": codigo_ep,
                        "resultat": "ERROR", "error": str(e)})
            print(f"ERROR: {e}", file=sys.stderr)
            return 1
        _audit_log({"accio": "subir_factura_ecooparts", "pedido": codigo_ep,
                    "factura": c.nombre_pdf, "bytes": octets, "resultat": "OK"})
        print(f"\n✔ Factura {c.nombre_pdf} pujada al pedido {codigo_ep} ({octets} bytes) "
              "i enviament restaurat (Enviado).")
        return 0


def cmd_procesar_facturas_ecooparts(limite: int | None, dry_run: bool) -> int:
    """Puja les factures dels pedidos ENVIADOS que no en tenen, conservant l'enviament.
    `limite`: quants pedidos Enviado (els més recents) revisar; 0 = tots."""
    limite = _LIMITE_DEFECTO if limite is None else limite
    max_rows = _LIMITE_MAXIM if limite == 0 else limite
    sesion_vo = vc.SesionVO()
    sesion_ec = ec.SesionEcooparts()

    with httpx.Client(timeout=60.0) as cli_vo, ec.make_client(timeout=60.0) as cli_ec:
        print(f"Obtenint pedidos Enviado a Ecooparts (els {max_rows} més recents)...")
        try:
            enviados = ec.listar_pedidos_por_estado(
                sesion_ec, cli_ec, ec.ESTAT_ENVIADO, max_rows=max_rows)
        except ec.SinCredencialesEcoopartsError as e:
            print(f"\n⚠ {e}")
            return 1
        except (ec.EcoopartsError, ec.EcoopartsLoginError) as e:
            print(f"ERROR: {e}", file=sys.stderr)
            return 1
        if not enviados:
            print("Cap pedido Enviado a Ecooparts.")
            return 0
        print(f"  {len(enviados)} pedido(s) Enviado. Comprovant quins no tenen factura...")

        # --- 1. Sense factura a Ecooparts ---
        sense_factura = []
        fallos_ec: list[tuple[str, str]] = []
        for i, p in enumerate(enviados, 1):
            print(f"  [{i}/{len(enviados)}] {p.codigo_pedido}", end="\r")
            try:
                if not ec.tiene_factura(sesion_ec, cli_ec, p.idpedido):
                    sense_factura.append(p)
            except ec.EcoopartsError as e:
                fallos_ec.append((p.codigo_pedido, str(e)))
        print(" " * 60, end="\r")
        print(f"  {len(sense_factura)} sense factura, "
              f"{len(enviados) - len(sense_factura) - len(fallos_ec)} ja en tenen.")

        if fallos_ec:
            print(f"\nNO S'HA POGUT COMPROVAR ({len(fallos_ec)}):", file=sys.stderr)
            for codi, motiu in fallos_ec[:10]:
                print(f"  {codi:<16} {motiu}", file=sys.stderr)
            if len(fallos_ec) > 10:
                print(f"  ... i {len(fallos_ec) - 10} més", file=sys.stderr)
        if not sense_factura:
            print("\nRes a processar.")
            return 0 if not fallos_ec else 1

        # --- 2. Classificar: factura de VO + dades d'enviament a restaurar ---
        print("Classificant (consulta CRM + enviament actual a Ecooparts)...")
        clasifs: list[_ClasifFactura] = []
        try:
            for i, p in enumerate(sense_factura, 1):
                print(f"  [{i}/{len(sense_factura)}] {p.codigo_pedido}", end="\r")
                clasifs.append(_clasificar(sesion_ec, cli_ec, sesion_vo, cli_vo,
                                           p.codigo_pedido, p.idpedido))
        except vc.SinCredencialesVOError as e:
            print(f"\n⚠ {e}", file=sys.stderr)
            return 1
        print(" " * 60, end="\r")

        a_pujar = [c for c in clasifs if c.mode == "a_pujar"]
        a_avisar = [c for c in clasifs if c.mode == "avisar"]
        fallos_cl = [c for c in clasifs if c.mode == "fallo"]

        if a_pujar:
            print(f"\nFACTURES A PUJAR ({len(a_pujar)}), es restaurarà l'enviament:")
            for c in a_pujar:
                _mostrar_pla(c)
        if a_avisar:
            print(f"\nREVISAR MANUALMENT ({len(a_avisar)}):")
            for c in a_avisar:
                print(f"  {c.codigo:<16} {c.aviso}")
        if fallos_cl:
            print(f"\nFALLOS EN CLASSIFICACIÓ ({len(fallos_cl)}):", file=sys.stderr)
            for c in fallos_cl:
                print(f"  {c.codigo:<16} {c.error}", file=sys.stderr)
        if not a_pujar:
            print("\nRes a pujar.")
            return 0 if not (fallos_ec or fallos_cl) else 1

        # --- 3. Dry-run ---
        if dry_run:
            print(f"\n[--dry-run] {len(a_pujar)} pedido(s): pujada + restauració de l'enviament:")
            for c in a_pujar:
                _dry_run(sesion_ec, cli_ec, c)
            return 0

        # --- 4. Un sol "SI" ---
        print(f"\n{_AVIS_EMAIL}")
        resp = input(f"¿Pujar {len(a_pujar)} factura(es) i restaurar l'enviament de cada pedido? "
                     "Escriu SI per confirmar: ")
        if resp.strip().upper() != "SI":
            print("Cancel·lat, no s'ha escrit res.")
            return 1

        # --- 5. Execució ---
        ok: list[str] = []
        fallos: list[str] = []
        seguits = 0
        for c in a_pujar:
            try:
                octets = _pujar_i_restaurar(sesion_ec, cli_ec, sesion_vo, cli_vo, c)
                _audit_log({"accio": "subir_factura_ecooparts", "pedido": c.codigo,
                            "factura": c.nombre_pdf, "bytes": octets, "resultat": "OK"})
                print(f"  ✔ {c.codigo} → {c.nombre_pdf} (enviament restaurat)")
                ok.append(c.codigo)
                seguits = 0
            except PostPujadaError as e:
                _audit_log({"accio": "subir_factura_ecooparts", "pedido": c.codigo,
                            "resultat": "ERROR_SENSE_RESTAURAR", "error": str(e)})
                print(f"\n‼ ATURAT: {e}", file=sys.stderr)
                print(f"   Fets: {len(ok)} correctes abans d'aquest.", file=sys.stderr)
                return 1
            except Exception as e:  # noqa: BLE001 — l'enviament està restaurat (o no s'ha tocat)
                _audit_log({"accio": "subir_factura_ecooparts", "pedido": c.codigo,
                            "resultat": "ERROR", "error": str(e)})
                print(f"  ⚠ ERROR {c.codigo}: {e}", file=sys.stderr)
                fallos.append(c.codigo)
                seguits += 1
                if seguits >= _FALLOS_SEGUITS_MAX:
                    print(f"\n‼ ATURAT: {seguits} pedidos seguits amb error; no es continua.",
                          file=sys.stderr)
                    return 1

        print(f"\n{'=' * 48}")
        print(f"Factures : {len(ok):>3} pujades  {len(fallos):>3} fallos")
        if a_avisar:
            print(f"Revisar  : {len(a_avisar):>3} pedido(s) a gestionar manualment")
        return 0 if not fallos else 1
