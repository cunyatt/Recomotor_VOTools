"""Pendientes de cada plataforma, consultados en segundo plano al abrir la app.

Cada ``Fuente`` es una lista que una pantalla sabe clasificar (solo lectura):
se lanza con ``run_in_thread``, cada una por su cuenta, para que una
plataforma lenta o caída no frene a las demás. Nunca se escribe nada.

``Resumen`` guarda lo último que ha llegado de cada fuente. Lo leen el Inicio
(tarjetas), la barra lateral (contador) y cada ``PantallaLote``, que reutiliza
la lista ya clasificada en vez de volver a consultar al abrirse. Solo cuenta lo
procesable: lo mismo que la pantalla deja marcar.
"""

from __future__ import annotations

import importlib
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Callable, Mapping

from PySide6.QtCore import QObject, Signal

from vo_tools.errores import describir_error
from vo_tools.workers import run_in_thread


@dataclass(frozen=True)
class Fuente:
    key: str
    modulo: str      # key del módulo en modules.py
    nombre: str      # parte del módulo («Facturas»); vacío si el módulo solo tiene una
    servicio: str    # módulo Python con las funciones
    clasificar: str  # función de solo lectura que devuelve la lista clasificada
    procesable: str  # predicado: ¿la pantalla deja marcar esta fila?
    kwargs: Mapping[str, Any] = field(default_factory=dict)

    def fn_clasificar(self) -> Callable[..., list]:
        """Se busca al llamar, para que las pruebas puedan sustituirla."""
        return getattr(importlib.import_module(self.servicio), self.clasificar)

    def fn_procesable(self) -> Callable[[Any], bool]:
        return getattr(importlib.import_module(self.servicio), self.procesable)


FUENTES: tuple[Fuente, ...] = (
    Fuente("opisto_facturas", "opisto", "Facturas", "vo_tools.opisto.service",
           "clasificar_facturas", "factura_procesable"),
    Fuente("opisto_envios", "opisto", "Envíos", "vo_tools.opisto.service",
           "clasificar_envios", "envio_procesable"),
    Fuente("opisto_preparar", "opisto", "Para preparar", "vo_tools.opisto.service",
           "clasificar_para_preparar", "para_preparar_procesable"),
    Fuente("ecooparts_envios", "ecooparts", "Envíos y roturas", "vo_tools.ecooparts.service",
           "clasificar_envios", "envio_procesable"),
    # Al arrancar solo los 20 Enviado más recientes, como la pantalla por defecto.
    Fuente("ecooparts_facturas", "ecooparts", "Facturas", "vo_tools.ecooparts.service",
           "clasificar_facturas", "factura_procesable", {"limite": 20}),
    Fuente("ricambipro", "ricambipro", "", "vo_tools.ricambipro.service",
           "clasificar_pendientes", "es_procesable"),
    Fuente("francecasse", "francecasse", "", "vo_tools.francecasse.service",
           "clasificar_pendientes", "es_procesable"),
    Fuente("neryus_pedidos", "neryus_uwp", "Crear pedidos", "vo_tools.neryus_uwp.pedidos_service",
           "clasificar_pedidos", "pedido_procesable"),
    Fuente("neryus_uwp", "neryus_uwp", "Marcar enviados", "vo_tools.neryus_uwp.service",
           "clasificar_pendientes", "es_procesable"),
    Fuente("ebay", "ebay", "", "vo_tools.ebay.service",
           "clasificar_pendientes", "es_procesable"),
    Fuente("ovoko", "ovoko", "", "vo_tools.ovoko.service",
           "clasificar_pendientes", "es_procesable"),
)


def buscar(key: str) -> Fuente:
    for f in FUENTES:
        if f.key == key:
            return f
    raise KeyError(key)


def de_modulo(modulo: str) -> list[Fuente]:
    return [f for f in FUENTES if f.modulo == modulo]


@dataclass
class Estado:
    cargando: bool = False
    clasifs: list | None = None    # última lista clasificada (None = nunca ha llegado)
    pendientes: int | None = None  # procesables de esa lista
    error: str = ""                # texto de describir_error si la última consulta falló
    hora: datetime | None = None
    version: int = 0               # sube con cada lista nueva

    def texto(self) -> str:
        """Lo que se enseña en la tarjeta y en el tooltip del menú."""
        if self.cargando:
            return "Consultando…"
        if self.error:
            return "Error"  # el detalle va en el tooltip
        if self.pendientes is None:
            return "Sin consultar"
        if self.pendientes == 0:
            return "Al día"
        return f"{self.pendientes} pendiente(s)"


class Resumen(QObject):
    cambiado = Signal(str)  # key de la fuente

    def __init__(self) -> None:
        super().__init__()
        self._estados = {f.key: Estado() for f in FUENTES}

    def estado(self, key: str) -> Estado:
        return self._estados[key]

    def ocupado(self) -> bool:
        return any(e.cargando for e in self._estados.values())

    def actualizar(self) -> None:
        """Consulta cada fuente en su propio hilo; las que siguen en marcha se saltan."""
        for f in FUENTES:
            e = self._estados[f.key]
            if e.cargando:
                continue
            e.cargando = True
            self.cambiado.emit(f.key)
            run_in_thread(f.fn_clasificar(), **dict(f.kwargs),
                          on_ok=lambda clasifs, f=f: self._al_llegar(f, clasifs),
                          on_error=lambda exc, f=f: self._al_fallar(f, exc))

    def _al_llegar(self, f: Fuente, clasifs: list) -> None:
        self._estados[f.key].cargando = False
        self.guardar(f.key, clasifs)

    def _al_fallar(self, f: Fuente, exc: BaseException) -> None:
        e = self._estados[f.key]
        e.cargando = False
        e.error = describir_error(exc)
        e.pendientes = None
        self.cambiado.emit(f.key)

    def guardar(self, key: str, clasifs: list) -> None:
        """Lista nueva de la fuente (de la consulta de fondo o de la pantalla)."""
        procesable = buscar(key).fn_procesable()
        e = self._estados[key]
        e.clasifs = list(clasifs)
        e.pendientes = sum(1 for c in e.clasifs if procesable(c))
        e.error = ""
        e.hora = datetime.now()
        e.version += 1
        self.cambiado.emit(key)

    def fijar_pendientes(self, key: str, n: int) -> None:
        """Tras procesar en la pantalla quedan ``n`` (la lista no cambia)."""
        self._estados[key].pendientes = n
        self.cambiado.emit(key)

    def total_modulo(self, modulo: str) -> tuple[int, bool]:
        """(pendientes conocidos del módulo, ¿alguna fuente ha fallado?)."""
        estados = [self._estados[f.key] for f in de_modulo(modulo)]
        return (sum(e.pendientes or 0 for e in estados),
                any(e.error and not e.cargando for e in estados))


_resumen: Resumen | None = None


def resumen() -> Resumen:
    """El de toda la app (se crea al pedirlo, ya con QApplication)."""
    global _resumen
    if _resumen is None:
        _resumen = Resumen()
    return _resumen


def reiniciar() -> None:
    """Olvida todo lo consultado (para las pruebas)."""
    global _resumen
    _resumen = None
