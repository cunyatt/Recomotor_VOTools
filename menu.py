"""Menú interactivo para gestionar facturas y envíos en marketplaces —
pensado para el equipo de VO, sin necesidad de usar la línea de comandos.

Ejecutar con doble clic en Iniciar.bat, o `python menu.py` desde esta
misma carpeta.
"""

from __future__ import annotations

import sys

import recomotor_conectors.marketplaces.ecooparts.client as ec
import recomotor_conectors.marketplaces.opisto.client as oc
import src.marketplaces.ricambipro.client as rp
import src.crm.vo_client as vc
from src.flujos.subir_factura import cmd_listar, cmd_subir, cmd_subir_todas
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
from src.flujos.marcar_enviado_pro import (
    cmd_procesar_pendientes_pro,
    cmd_ver_pendientes_pro,
)
import recomotor_conectors.marketplaces.francecasse.client as fcc
import src.marketplaces.pro.client as pro
from src.flujos.reembolsos_ovoko import (
    cmd_procesar_reembolsos_ovoko,
    cmd_ver_reembolsos_ovoko,
)
import src.marketplaces.ovoko.client as ovoko

if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    except (AttributeError, ValueError):
        pass


def _pausa() -> None:
    input("\nPulsa Enter para volver al menú...")


def _ejecutar(accion) -> None:
    """Envuelve cada opción: nunca cierra el programa por un fallo, y avisa
    con mensaje claro si faltan credenciales en vez de un traceback críptico."""
    try:
        accion()
    except oc.SinCredencialesOpistoError as e:
        print(f"\n⚠ {e}")
        print("  Usa set_Credenciales_Opisto.bat para configurarlas.")
    except vc.SinCredencialesVOError as e:
        print(f"\n⚠ {e}")
        print("  Usa set_Credenciales_VO.bat para configurarlas.")
    except ec.SinCredencialesEcoopartsError as e:
        print(f"\n⚠ {e}")
        print("  Usa set_Credenciales_Ecooparts.bat para configurarlas.")
    except rp.SinCredencialesRicambiProError as e:
        print(f"\n⚠ {e}")
        print("  Usa set_Credenciales_Ricambipro.bat para configurarlas.")
    except fcc.SinCredencialesFranceCasseError as e:
        print(f"\n⚠ {e}")
        print("  Usa set_Credenciales_Francecasse.bat para configurarlas.")
    except pro.SinCredencialesProError as e:
        print(f"\n⚠ {e}")
        print("  Usa set_Credenciales_Pro.bat para configurarlas.")
    except ovoko.SinCredencialesOvokoError as e:
        print(f"\n⚠ {e}")
        print("  Usa set_Credenciales_Ovoko.bat para configurarlas.")
    except KeyboardInterrupt:
        print("\n(cancelado)")
    except Exception as e:  # noqa: BLE001 — el menú nunca debe cerrarse por un fallo
        print(f"\n⚠ Ha ocurrido un error inesperado: {e}")


# --- Helpers de entrada -----------------------------------------------------

def _con_pedido_opisto(fn) -> None:
    p = input("Número de pedido de Opisto: ").strip()
    if p:
        fn(p)


def _con_codigo_ep(fn) -> None:
    ep = input("Codi EP del pedido d'Ecooparts (p.ex. EP14320423505): ").strip()
    if ep:
        fn(ep)


def _con_numero_ricambipro(fn) -> None:
    n = input("Número de pedido RicambiPro (p.ex. 526374): ").strip()
    if n:
        fn(n)


def _con_id_francecasse(fn) -> None:
    n = input("id_order de FranceCasse (número de la URL del detalle, p.ex. 49572): ").strip()
    if n:
        fn(n)


# --- Definició de plataformes i accions -------------------------------------
# Estructura: list[ (nom_plataforma, list[ (etiqueta, fn_zero_args) ]) ]
# fn_zero_args s'executa dins _ejecutar() → errors de credencials capturats.

_PLATAFORMES: list[tuple[str, list[tuple[str, object]]]] = [
    ("Opisto", [
        ("Ver facturas pendientes de subir",
         lambda: cmd_listar(None)),
        ("Subir TODAS las facturas pendientes",
         lambda: cmd_subir_todas(None, None)),
        ("Subir la factura de UN pedido concreto",
         lambda: _con_pedido_opisto(lambda p: cmd_subir(p, None, False))),
        ("Ver pedidos pendientes de marcar como enviados",
         lambda: cmd_listar_por_enviar(None, None, marcar_todos=True)),
        ("Marcar UN pedido como enviado",
         lambda: _con_pedido_opisto(lambda p: cmd_marcar_enviado(p, None, False))),
    ]),
    ("Ecooparts", [
        ("Procesar UN pedido (envío / rotura)",
         lambda: _con_codigo_ep(lambda ep: cmd_marcar_enviado_ecooparts(ep, False))),
        ("Procesar TODOS los pendientes",
         lambda: cmd_procesar_pendientes_ecooparts(False)),
        ("Subir la factura de UN pedido",
         lambda: _con_codigo_ep(lambda ep: cmd_subir_factura_ecooparts(ep, False))),
        ("Subir facturas de los pedidos ENVIADOS sin factura",
         lambda: cmd_procesar_facturas_ecooparts(None, False)),
    ]),
    ("RicambiPro", [
        ("Procesar UN pedido (envío)",
         lambda: _con_numero_ricambipro(lambda n: cmd_marcar_enviado_ricambipro(n, False))),
        ("Procesar TODOS los pendientes",
         lambda: cmd_procesar_pendientes_ricambipro(False)),
    ]),
    ("FranceCasse", [
        ("Procesar UN pedido (envío)",
         lambda: _con_id_francecasse(lambda n: cmd_marcar_enviado_francecasse(n, False))),
        ("Procesar TODOS los pendientes",
         lambda: cmd_procesar_pendientes_francecasse(False)),
    ]),
    ("Neryus / UWP", [
        ("Ver pedidos pendientes (embalado)",
         lambda: cmd_ver_pendientes_pro()),
        ("Procesar TODOS los pendientes",
         lambda: cmd_procesar_pendientes_pro(False)),
    ]),
    ("Ovoko", [
        ("Ver reembolsos pendientes",
         lambda: cmd_ver_reembolsos_ovoko()),
        ("Procesar TODOS los reembolsos",
         lambda: cmd_procesar_reembolsos_ovoko(False)),
    ]),
]


# --- Navegació genèrica -----------------------------------------------------

def _menu_plataforma(nom: str, accions: list[tuple[str, object]]) -> None:
    while True:
        print("\n" + "-" * 52)
        print(f"  {nom.upper()}")
        print("-" * 52)
        for i, (etiqueta, _) in enumerate(accions, 1):
            print(f"  {i}) {etiqueta}")
        print("  0) Volver")
        opcion = input("\nElige una opción: ").strip()

        if opcion == "0":
            return
        try:
            idx = int(opcion) - 1
        except ValueError:
            print("Opción no reconocida.")
            continue
        if not (0 <= idx < len(accions)):
            print("Opción no reconocida.")
            continue
        _ejecutar(accions[idx][1])
        _pausa()


def main() -> int:
    while True:
        print("\n" + "=" * 52)
        print("  MARKETPLACES — Facturas y envíos")
        print("=" * 52)
        for i, (nom, _) in enumerate(_PLATAFORMES, 1):
            print(f"  {i}) {nom} →")
        print("  0) Salir")
        opcion = input("\nElige una opción: ").strip()

        if opcion == "0":
            print("Hasta luego.")
            return 0
        try:
            idx = int(opcion) - 1
        except ValueError:
            print("Opción no reconocida.")
            continue
        if not (0 <= idx < len(_PLATAFORMES)):
            print("Opción no reconocida.")
            continue
        nom, accions = _PLATAFORMES[idx]
        _menu_plataforma(nom, accions)


if __name__ == "__main__":
    raise SystemExit(main())
