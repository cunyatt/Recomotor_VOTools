"""Flux: marcar enviado a la plataforma PRO (pro.mbrev.es) — Neryus (enviat
directe) i UWP/Desguazon (amb transportista+tracking d'Almacén).

Cada pid pendent es classifica primer (sense escriure res):
  1. Consulta Almacén amb codigo_pedido_plataforma=pid.
  2. Si l'estat no és l'admès (o el pid no existeix a Almacén) → "avisar".
     Neryus: només RECOGIDO. UWP/Desguazon: RECOGIDO o COMPLETADO.
  3. Neryus → mode "neryus" (enviat directe, sense dades d'Almacén per a
     l'acció en si, però igualment cal la guarda RECOGIDO abans).
  4. Uwp/Desguazon → agafa transportista+tracking de la peça a Almacén i
     resol el transportista contra el datalist real de PRO (lectura, sense
     escriure); si no hi ha tracking o el transportista no té una
     coincidència exacta i única → "avisar".

Neryus i UWP es processen en blocs separats, cadascun amb el seu propi "SI".
"""

from __future__ import annotations

import json
import sys
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

import httpx

import src.crm.vo_client as vc
import src.marketplaces.almacen.client as al
import src.marketplaces.pro.client as pro


# --- Audit log ---------------------------------------------------------------

def _audit_log_path() -> Path:
    from src.lib.credencials import appdata_dir
    return appdata_dir() / "pro_audit.jsonl"


def _audit_log(entry: dict) -> None:
    entry["ts"] = datetime.now(timezone.utc).isoformat()
    try:
        with _audit_log_path().open("a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")
    except OSError:
        pass


# --- Classificació ------------------------------------------------------

@dataclass
class _ClasifPro:
    pid: str
    plataforma: str
    mode: str = ""  # "neryus" | "uwp" | "avisar" | "fallo"
    transportista_id: int | None = None
    transportista_nombre: str = ""
    tracking: str = ""
    trans_value: str = ""  # opció exacta del datalist de PRO, ja resolta
    aviso: str = ""
    error: str = ""
    estado_almacen: str = ""  # nom de l'estat a Almacén (p.ex. "ASIGNADO")


# Estats d'Almacén en què ja es pot marcar enviat: Neryus només RECOGIDO;
# UWP/Desguazon també COMPLETADO (decisió de l'usuari 26/10/2026).
_ESTADOS_NERYUS = (al.ESTAT_RECOGIDO,)
_ESTADOS_UWP = (al.ESTAT_RECOGIDO, al.ESTAT_COMPLETADO)


def _decidir_pid(sesion_vo: vc.SesionVO, cli_vo: httpx.Client,
                  token: str, cli_pro: httpx.Client,
                  fila: pro.PedidoProPendiente) -> _ClasifPro:
    estados = _ESTADOS_UWP if fila.es_uwp else _ESTADOS_NERYUS
    try:
        seg = al.obtener_seguimiento_almacen(sesion_vo, cli_vo, fila.pid,
                                              estados_admitidos=estados)
    except al.PedidoNoRecogidoError as e:
        esperats = "/".join(x.lower() for x in e.estados_admitidos)
        return _ClasifPro(fila.pid, fila.plataforma, mode="avisar",
                          aviso=f"encara no {esperats} (estat: {e.estado_nombre})",
                          estado_almacen=e.estado_nombre)
    except al.PedidoAlmacenNoEncontradoError as e:
        return _ClasifPro(fila.pid, fila.plataforma, mode="avisar",
                          aviso=f"no trobat a Almacén — {e}",
                          estado_almacen="NO ENCONTRADO")
    except al.AlmacenError as e:
        return _ClasifPro(fila.pid, fila.plataforma, mode="fallo",
                          error=f"Almacén: {e}")

    if fila.es_neryus:
        return _ClasifPro(fila.pid, fila.plataforma, mode="neryus",
                          estado_almacen=seg.estado_nombre)

    if fila.es_uwp:
        pieza = al.pieza_por_referencia(seg, None)
        if pieza is None or not pieza.numero_seguimiento or pieza.numero_seguimiento == "-":
            return _ClasifPro(fila.pid, fila.plataforma, mode="avisar",
                              aviso="sense tracking a Almacén",
                              estado_almacen=seg.estado_nombre)
        try:
            trans_value = pro.resolver_transportista(
                token, cli_pro, fila.pid, pieza.transportista_nombre)
        except pro.TransportistaProDesconegutError as e:
            return _ClasifPro(fila.pid, fila.plataforma, mode="avisar", aviso=str(e))
        except pro.ProError as e:
            return _ClasifPro(fila.pid, fila.plataforma, mode="fallo", error=f"PRO: {e}")
        return _ClasifPro(
            fila.pid, fila.plataforma, mode="uwp",
            transportista_id=pieza.transportista_id,
            transportista_nombre=pieza.transportista_nombre,
            tracking=pieza.numero_seguimiento,
            trans_value=trans_value,
            estado_almacen=seg.estado_nombre)

    return _ClasifPro(fila.pid, fila.plataforma, mode="avisar",
                      aviso=f"plataforma PRO desconeguda: {fila.plataforma!r}")


def _clasificar_tots(sesion_vo: vc.SesionVO, cli_vo: httpx.Client,
                     token: str, cli_pro: httpx.Client,
                     pendents: list[pro.PedidoProPendiente]) -> list[_ClasifPro]:
    resultat: list[_ClasifPro] = []
    for i, fila in enumerate(pendents, 1):
        print(f"  [{i}/{len(pendents)}] {fila.pid:<10} {fila.plataforma}...", end="\r")
        try:
            resultat.append(_decidir_pid(sesion_vo, cli_vo, token, cli_pro, fila))
        except Exception as e:  # noqa: BLE001
            resultat.append(_ClasifPro(fila.pid, fila.plataforma, mode="fallo", error=str(e)))
    print(" " * 60, end="\r")
    return resultat


# --- Comandes -------------------------------------------------------------

def cmd_ver_pendientes_pro() -> int:
    """Només lectura: llista i classifica els pendents d'embalado."""
    token = pro.cargar_credenciales_pro()
    sesion_vo = vc.SesionVO()

    with httpx.Client(timeout=60.0) as cli_vo, pro.make_client() as cli_pro:
        print("Obtenint pedidos pendents (embalado) a PRO...")
        pendents = pro.listar_pendientes_embalado(token, cli_pro)
        if not pendents:
            print("Cap pedido pendent d'embalado a PRO.")
            return 0
        print(f"  {len(pendents)} pedido(s) pendent(s).")

        print("Classificant (consulta Almacén + PRO)...")
        clasifs = _clasificar_tots(sesion_vo, cli_vo, token, cli_pro, pendents)

    _mostrar_clasificacio(clasifs)
    return 0


def _mostrar_clasificacio(clasifs: list[_ClasifPro]) -> None:
    neryus = [c for c in clasifs if c.mode == "neryus"]
    uwp = [c for c in clasifs if c.mode == "uwp"]
    a_avisar = [c for c in clasifs if c.mode == "avisar"]
    fallos = [c for c in clasifs if c.mode == "fallo"]

    if neryus:
        print(f"\nNERYUS — enviat directe ({len(neryus)}):")
        for c in neryus:
            print(f"  {c.pid:<10} {c.plataforma}")

    if uwp:
        print(f"\nUWP/DESGUAZON — amb transportista+tracking ({len(uwp)}):")
        for c in uwp:
            print(f"  {c.pid:<10} {c.plataforma:<10} "
                  f"transportista={c.transportista_nombre or c.transportista_id}  "
                  f"tracking={c.tracking}")

    if a_avisar:
        print(f"\nREVISAR MANUALMENT ({len(a_avisar)}):")
        for c in a_avisar:
            print(f"  {c.pid:<10} {c.plataforma:<10} {c.aviso}")

    if fallos:
        print(f"\nFALLOS EN CLASSIFICACIÓ ({len(fallos)}):", file=sys.stderr)
        for c in fallos:
            print(f"  {c.pid:<10} {c.plataforma:<10} {c.error}", file=sys.stderr)


def cmd_procesar_pendientes_pro(dry_run: bool) -> int:
    token = pro.cargar_credenciales_pro()
    sesion_vo = vc.SesionVO()

    with httpx.Client(timeout=60.0) as cli_vo, pro.make_client() as cli_pro:
        print("Obtenint pedidos pendents (embalado) a PRO...")
        pendents = pro.listar_pendientes_embalado(token, cli_pro)
        if not pendents:
            print("Cap pedido pendent d'embalado a PRO.")
            return 0
        print(f"  {len(pendents)} pedido(s) pendent(s).")

        print("Classificant (consulta Almacén + PRO)...")
        clasifs = _clasificar_tots(sesion_vo, cli_vo, token, cli_pro, pendents)
        _mostrar_clasificacio(clasifs)

        neryus = [c for c in clasifs if c.mode == "neryus"]
        uwp = [c for c in clasifs if c.mode == "uwp"]

        if not neryus and not uwp:
            print("\nRes a processar.")
            return 0

        if dry_run:
            print("\n--- DRY-RUN ---")
            for c in neryus:
                pro.marcar_enviado_neryus(token, cli_pro, c.pid, dry_run=True)
            for c in uwp:
                pro.marcar_enviado_uwp(token, cli_pro, c.pid, c.transportista_nombre,
                                       c.tracking, trans_value=c.trans_value, dry_run=True)
            return 0

        ok_neryus: list[str] = []
        fallos_neryus: list[str] = []

        if neryus:
            resp = input(f"\n¿Marcar {len(neryus)} pedido(s) com a enviats a NERYUS? "
                        "Escriu SI per confirmar: ")
            if resp.strip().upper() == "SI":
                for c in neryus:
                    try:
                        pro.marcar_enviado_neryus(token, cli_pro, c.pid)
                        if pro.verificar_enviado(token, cli_pro, c.pid):
                            _audit_log({"accio": "marcar_enviado_neryus", "pid": c.pid,
                                       "resultat": "OK"})
                            print(f"  ✔ {c.pid} marcat com a enviat (verificat)")
                            ok_neryus.append(c.pid)
                        else:
                            _audit_log({"accio": "marcar_enviado_neryus", "pid": c.pid,
                                       "resultat": "NO_VERIFICAT"})
                            print(f"  ⚠ {c.pid}: no s'ha pogut confirmar el canvi d'estat "
                                  "— revisar manualment.", file=sys.stderr)
                            fallos_neryus.append(c.pid)
                    except pro.ProError as e:
                        _audit_log({"accio": "marcar_enviado_neryus", "pid": c.pid,
                                   "resultat": "ERROR", "error": str(e)})
                        print(f"  ⚠ ERROR {c.pid}: {e}", file=sys.stderr)
                        fallos_neryus.append(c.pid)
            else:
                print("  Lot Neryus omès.")

        ok_uwp: list[str] = []
        fallos_uwp: list[str] = []

        if uwp:
            resp = input(f"\n¿Marcar {len(uwp)} pedido(s) com a enviats a UWP/DESGUAZON? "
                        "Escriu SI per confirmar: ")
            if resp.strip().upper() == "SI":
                for c in uwp:
                    try:
                        pro.marcar_enviado_uwp(
                            token, cli_pro, c.pid, c.transportista_nombre,
                            c.tracking, trans_value=c.trans_value)
                        if pro.verificar_enviado(token, cli_pro, c.pid):
                            _audit_log({"accio": "marcar_enviado_uwp", "pid": c.pid,
                                       "tracking": c.tracking, "trans": c.trans_value,
                                       "resultat": "OK"})
                            print(f"  ✔ {c.pid} marcat com a enviat (verificat)")
                            ok_uwp.append(c.pid)
                        else:
                            _audit_log({"accio": "marcar_enviado_uwp", "pid": c.pid,
                                       "tracking": c.tracking, "resultat": "NO_VERIFICAT"})
                            print(f"  ⚠ {c.pid}: no s'ha pogut confirmar el canvi d'estat "
                                  "— revisar manualment.", file=sys.stderr)
                            fallos_uwp.append(c.pid)
                    except pro.ProError as e:
                        _audit_log({"accio": "marcar_enviado_uwp", "pid": c.pid,
                                   "resultat": "ERROR", "error": str(e)})
                        print(f"  ⚠ ERROR {c.pid}: {e}", file=sys.stderr)
                        fallos_uwp.append(c.pid)
            else:
                print("  Lot UWP omès.")

    print(f"\n{'=' * 52}")
    print(f"Neryus : {len(ok_neryus):>3} ok  {len(fallos_neryus):>3} fallos/pendents")
    print(f"UWP    : {len(ok_uwp):>3} ok  {len(fallos_uwp):>3} fallos/pendents")
    return 0 if not (fallos_neryus or fallos_uwp) else 1
