"""Registro de módulos: la lista de lo que aparece en el menú lateral.

Cada módulo es un ``ModuleDef``. Su código solo se importa cuando alguien
lo abre (``crear``). Los que aún no se han pasado a la app tienen
``crear=None`` y abren un aviso que indica la opción del menú de consola
(``Iniciar.bat``) que sigue haciendo ese trabajo.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

from PySide6.QtWidgets import QWidget

from vo_tools.edicion import modulo_visible


@dataclass(frozen=True)
class ModuleDef:
    key: str
    title: str
    subtitle: str
    section: str
    icon_name: str
    area: str  # "VO" | "Marketplaces" | "Común"
    descripcion: str
    crear: Callable[[], QWidget] | None = None
    # Para los pendientes de migrar: dónde está hoy en el menú de consola.
    en_consola: str = ""

    @property
    def migrado(self) -> bool:
        return self.crear is not None


def _crear_inicio() -> QWidget:
    from vo_tools.inicio.widget import InicioWidget
    return InicioWidget()


def _crear_neryus_uwp() -> QWidget:
    from vo_tools.neryus_uwp.widget import NeryusWidget
    return NeryusWidget()


def _crear_opisto() -> QWidget:
    from vo_tools.opisto.widget import OpistoWidget
    return OpistoWidget()


def _crear_ecooparts() -> QWidget:
    from vo_tools.ecooparts.widget import EcoopartsWidget
    return EcoopartsWidget()


def _crear_ricambipro() -> QWidget:
    from vo_tools.ricambipro.widget import RicambiProWidget
    return RicambiProWidget()


def _crear_francecasse() -> QWidget:
    from vo_tools.francecasse.widget import FranceCasseWidget
    return FranceCasseWidget()


def _crear_consultas_almacen() -> QWidget:
    from vo_tools.consultas_almacen.widget import ConsultasAlmacenWidget
    return ConsultasAlmacenWidget()


def _crear_cancelaciones() -> QWidget:
    from vo_tools.cancelaciones.widget import CorreosWidget
    return CorreosWidget()


def _crear_ebay() -> QWidget:
    from vo_tools.ebay.widget import EbayWidget
    return EbayWidget()


def _crear_chats() -> QWidget:
    from vo_tools.chats.widget import ChatsWidget
    return ChatsWidget()


def _crear_ovoko() -> QWidget:
    from vo_tools.ovoko.widget import OvokoWidget
    return OvokoWidget()


MODULOS: tuple[ModuleDef, ...] = (
    ModuleDef("inicio", "Inicio", "Resumen de módulos", "General", "inicio", "Común",
              "Accesos a todos los módulos.", crear=_crear_inicio),
    ModuleDef("opisto", "Opisto", "Facturas y envíos", "Plataformas", "factura",
              "Marketplaces",
              "Subir facturas de VO a Opisto y marcar pedidos como enviados.",
              crear=_crear_opisto),
    ModuleDef("ecooparts", "Ecooparts", "Envíos, roturas y facturas", "Plataformas",
              "envio", "Marketplaces",
              "Marcar enviados o rotura de stock y subir facturas de pedidos enviados.",
              crear=_crear_ecooparts),
    ModuleDef("ricambipro", "RicambiPro", "Envíos", "Plataformas", "envio",
              "Marketplaces", "Marcar pedidos como enviados con su seguimiento.",
              crear=_crear_ricambipro),
    ModuleDef("francecasse", "FranceCasse", "Envíos", "Plataformas", "envio",
              "Marketplaces", "Marcar pedidos como enviados con su seguimiento.",
              crear=_crear_francecasse),
    ModuleDef("neryus_uwp", "Neryus / UWP", "Crear pedidos y envíos", "Plataformas",
              "paquete", "Marketplaces",
              "Crea en VO las ventas de los pedidos nuevos de Neryus y marca como enviados "
              "los pendientes de PRO.",
              crear=_crear_neryus_uwp),
    ModuleDef("ebay", "eBay", "Envíos y seguimiento", "Plataformas", "envio", "Marketplaces",
              "Generar en VO el envío de los pedidos de eBay y subir el seguimiento a eBay.",
              crear=_crear_ebay),
    ModuleDef("ovoko", "Ovoko", "Reembolsos", "Plataformas", "reembolso",
              "Marketplaces", "Subir las facturas de crédito de los reembolsos pendientes.",
              crear=_crear_ovoko),
    ModuleDef("correos", "Correos", "Cancelaciones y recogidas", "Plataformas",
              "correo", "Marketplaces",
              "Pedidos cancelados por correo (Ovoko, B-Parts y RecambioFácil) y respuestas a "
              "las preguntas de recogida de B-Parts según el estado en Almacén.",
              crear=_crear_cancelaciones),
    ModuleDef("chats", "Chats", "WhatsApp y eBay", "Plataformas", "mensaje", "Común",
              "Conversaciones con clientes de WhatsApp (respond.io) y eBay en una sola "
              "bandeja: leer y responder.",
              crear=_crear_chats),
    ModuleDef("consultas_almacen", "Consultas almacén", "Telegram del almacén", "Almacén",
              "mensaje", "Común",
              "Enviar una consulta sobre una pieza (ID, nombre y ubicación) al grupo de "
              "Telegram del almacén.",
              crear=_crear_consultas_almacen),
)


def modulos_visibles() -> list[ModuleDef]:
    return [m for m in MODULOS if modulo_visible(m.key)]


def buscar(key: str) -> ModuleDef:
    for m in MODULOS:
        if m.key == key:
            return m
    raise KeyError(key)
