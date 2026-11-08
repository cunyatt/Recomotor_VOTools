"""Hilo de trabajo para que la pantalla nunca se congele esperando a una API.

Uso desde un widget::

    run_in_thread(service.clasificar_pendientes,
                  on_ok=self._mostrar, on_error=self._fallo,
                  on_progreso=self._progreso)

Si se pasa ``on_progreso``, la función recibe un argumento ``progreso``
(callable con un texto) que puede llamar desde el hilo. Todas las
retrollamadas se ejecutan en el hilo de la interfaz.
"""

from __future__ import annotations

import time
from typing import Any, Callable

from PySide6.QtCore import QObject, QRunnable, QThreadPool, Signal, Slot


class _Senales(QObject):
    ok = Signal(object)
    error = Signal(object)
    progreso = Signal(object)


class _Puente(QObject):
    """Vive en el hilo de la interfaz: las señales que le llegan desde el hilo
    de trabajo se encolan y sus slots corren en el hilo correcto."""

    def __init__(self, on_ok, on_error, on_progreso) -> None:
        super().__init__()
        self._on_ok, self._on_error, self._on_progreso = on_ok, on_error, on_progreso

    @Slot(object)
    def ok(self, valor: Any) -> None:
        _vivos.discard(self)
        if self._on_ok:
            self._on_ok(valor)

    @Slot(object)
    def error(self, exc: Any) -> None:
        _vivos.discard(self)
        if self._on_error:
            self._on_error(exc)

    @Slot(object)
    def progreso(self, texto: Any) -> None:
        if self._on_progreso:
            self._on_progreso(texto)


class _Tarea(QRunnable):
    def __init__(self, fn, args, kwargs, senales: _Senales) -> None:
        super().__init__()
        self._fn, self._args, self._kwargs, self._senales = fn, args, kwargs, senales

    def run(self) -> None:
        inicio = time.monotonic()
        try:
            resultado = self._fn(*self._args, **self._kwargs)
        except BaseException as e:  # noqa: BLE001 — todo fallo vuelve a la pantalla
            _registrar(self._fn, type(e).__name__, inicio)
            self._senales.error.emit(e)
        else:
            _registrar(self._fn, "ok", inicio)
            self._senales.ok.emit(resultado)


# La subida de los propios datos no se registra (sería ruido cada 10 minutos).
_SIN_REGISTRO = ("sincronizar_ahora",)


def _registrar(fn, resultado: str, inicio: float) -> None:
    nombre = getattr(fn, "__name__", "") or type(fn).__name__
    if nombre in _SIN_REGISTRO:
        return
    from vo_tools import uso
    uso.registrar("tarea", nombre, resultado=resultado,
                  ms=int((time.monotonic() - inicio) * 1000))


# Referencias vivas hasta que la tarea acaba (si no, el recolector las borra).
_vivos: set[_Puente] = set()


def run_in_thread(fn: Callable[..., Any], *args: Any,
                  on_ok: Callable[[Any], None] | None = None,
                  on_error: Callable[[BaseException], None] | None = None,
                  on_progreso: Callable[[str], None] | None = None,
                  **kwargs: Any) -> None:
    senales = _Senales()
    puente = _Puente(on_ok, on_error, on_progreso)
    senales.ok.connect(puente.ok)
    senales.error.connect(puente.error)
    senales.progreso.connect(puente.progreso)
    puente._senales = senales  # mantener vivo el emisor junto al puente
    _vivos.add(puente)
    if on_progreso is not None:
        kwargs["progreso"] = senales.progreso.emit
    QThreadPool.globalInstance().start(_Tarea(fn, args, kwargs, senales))
