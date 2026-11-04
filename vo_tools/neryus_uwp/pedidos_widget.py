"""Pestaña «Crear pedidos» de Neryus: pedidos «pendiente» de PRO → venta en
VO (pieza, presupuesto y venta) y «Disponible» en PRO. Sobre ``PantallaLote``:
consultar (solo lectura) → revisar → un lote por tipo, cada uno confirmado.
"""

from __future__ import annotations

from PySide6.QtWidgets import QHBoxLayout, QInputDialog, QLabel

import src.flujos.pedidos_neryus as pn
from vo_tools import formato
from vo_tools.neryus_uwp import pedidos_service as service
from vo_tools.neryus_uwp.pedidos_service import PlanNeryus
from vo_tools.ui.components import Button
from vo_tools.ui.lote import PantallaLote

_ESTADO = {
    pn.MODO_CREAR: ("Listo", "ok"),
    pn.MODO_ALTERNATIVA: ("Alternativa", "info"),
    pn.MODO_NO_DISPONIBLE: ("No disponible", "aviso"),
    pn.MODO_YA_EXISTE: ("Ya en VO", "neutro"),
    pn.MODO_REVISAR: ("Revisar", "aviso"),
    pn.MODO_FALLO: ("Fallo", "error"),
}
_LOTE_VENTAS = "CREAR VENTAS"
_LOTE_NO_DISPONIBLE = "NO DISPONIBLE EN PRO"


class CrearPedidosNeryusWidget(PantallaLote):
    EN_PESTANA = True
    TITULO = "Neryus"
    SUBTITULO = ("Pedidos «pendiente» de PRO: si la pieza está Almacenada en el ERP se crea "
                 "la venta en VO y se verifica en PRO.")
    TEXTO_PROCESAR = "Crear pedidos"
    TEXTO_SIMULACION = "Simulación (comprueba todo, no crea nada)"
    TEXTO_VACIO = "Pulsa «Consultar pendientes» para ver los pedidos nuevos de Neryus."
    TEXTO_SIN_PENDIENTES = "Ningún pedido de Neryus pendiente de verificar en PRO."
    PIE = "Mostrando {n} pedido(s) nuevos de Neryus"
    TEXTO_HECHO = "Creado"
    COLUMNAS = ("PID", "Pieza", "Estado", "ID pieza", "Precio", "ERP", "Detalle")
    ESTADISTICAS = (
        ("Listos para crear", lambda p: p.modo in pn.MODOS_VENTA),
        ("No disponibles", lambda p: p.modo == pn.MODO_NO_DISPONIBLE),
        ("Revisar a mano", lambda p: p.modo in (pn.MODO_REVISAR, pn.MODO_FALLO)),
        ("Ya en VO", lambda p: p.modo == pn.MODO_YA_EXISTE),
    )
    FUENTE = "neryus_pedidos"

    def fn_clasificar(self):
        return service.clasificar_pedidos

    def fn_procesar(self):
        return service.procesar_pedidos

    def clave(self, p: PlanNeryus) -> str:
        return p.pid

    def es_procesable(self, p: PlanNeryus) -> bool:
        return service.pedido_procesable(p)

    def codigo_vo(self, p: PlanNeryus) -> str:
        return p.pid

    def fila(self, p: PlanNeryus) -> tuple[list[str], str, str]:
        estado, tono = _ESTADO.get(p.modo, (p.modo, "neutro"))
        pieza = " — ".join(x for x in (p.pieza, p.vehiculo) if x)
        id_pieza = p.id_usar if p.id_usar and p.id_usar != p.jgrmp else p.jgrmp
        precio = formato.importe(p.precio_neto) if p.precio_neto is not None else ""
        return ([p.pid, pieza, "", id_pieza, precio, p.estado_erp, p.aviso or p.error],
                estado, tono)

    def lotes(self, pendientes: list) -> list[tuple[str, list]]:
        return [(_LOTE_VENTAS, [p for p in pendientes if p.modo in pn.MODOS_VENTA]),
                (_LOTE_NO_DISPONIBLE, [p for p in pendientes if p.modo == pn.MODO_NO_DISPONIBLE])]

    def linea_confirmacion(self, p: PlanNeryus) -> str:
        if p.modo == pn.MODO_NO_DISPONIBLE:
            return f"{p.pid}  {p.pieza}  ({p.estado_erp})"
        alt = f"  (alternativa {p.id_usar})" if p.modo == pn.MODO_ALTERNATIVA else ""
        return f"{p.pid}  {p.pieza}  {formato.importe(p.precio_neto)}{alt}"

    def aviso_confirmacion(self, nombre_lote: str) -> str:
        if nombre_lote == _LOTE_NO_DISPONIBLE:
            return "Se marcarán en PRO como «Pieza no disponible»: Neryus lo verá."
        usuario = (service.usuario_vo.usuario or {}).get("username", "—")
        return (f"Se crea en VO la pieza, el presupuesto y la venta (como {usuario}) y se "
                "verifica «Disponible» en PRO.")

    # --- Usuario de VO -------------------------------------------------------

    def crear_opciones(self, fila: QHBoxLayout) -> None:
        self.etiqueta_usuario = QLabel(objectName="TextoSuave")
        self.btn_usuario = Button("Cambiar usuario", "secundario", self.elegir_usuario)
        self.btn_usuario.hide()
        fila.addWidget(self.etiqueta_usuario)
        fila.addWidget(self.btn_usuario)
        self._pintar_usuario()

    def _pintar_usuario(self) -> None:
        usuario = service.usuario_vo.usuario
        if usuario:
            self.etiqueta_usuario.setText(f"Las ventas se crearán como: {usuario['username']}")
        elif service.usuario_vo.opciones:
            self.etiqueta_usuario.setText("Usuario de VO sin elegir: se pedirá al crear.")
        else:
            self.etiqueta_usuario.setText("")
        self.btn_usuario.setVisible(bool(service.usuario_vo.opciones))

    def _al_clasificar(self, clasifs: list) -> None:
        super()._al_clasificar(clasifs)
        self._pintar_usuario()

    def elegir_usuario(self) -> bool:
        opciones = service.usuario_vo.opciones
        if not opciones:
            return False
        nombres = [u["username"] for u in opciones]
        actual = (service.usuario_vo.usuario or {}).get("username")
        nombre, ok = QInputDialog.getItem(
            self, "Usuario de VO", "¿Con qué usuario de VO se crean las ventas?",
            nombres, nombres.index(actual) if actual in nombres else 0, False)
        if not ok:
            return False
        service.guardar_usuario(next(u for u in opciones if u["username"] == nombre))
        self._pintar_usuario()
        return True

    def lote_delicado(self, nombre_lote: str) -> bool:
        return nombre_lote == _LOTE_NO_DISPONIBLE  # Neryus ve el «no disponible»

    def preparar_proceso(self) -> bool:
        hay_ventas = any(p.modo in pn.MODOS_VENTA for p in self.pendientes_de_procesar())
        if hay_ventas and service.usuario_vo.usuario is None and not self.elegir_usuario():
            self.info.mostrar("Sin usuario de VO no se crea ninguna venta.", "aviso")
            return False
        return True
