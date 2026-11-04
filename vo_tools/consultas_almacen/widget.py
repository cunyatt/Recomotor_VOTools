"""Pantalla «Consultas almacén»: ID de la pieza → nombre y ubicación del ERP →
consulta escrita → mensaje al grupo de Telegram del almacén."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QVBoxLayout,
    QWidget,
)

from vo_tools.consultas_almacen import service
from vo_tools.errores import describir_error
from vo_tools.ui import components
from vo_tools.ui.components import Badge, Button, Card, InfoBar, cabecera_modulo
from vo_tools.workers import run_in_thread


class ConsultasAlmacenWidget(QWidget):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.pieza: service.PiezaErp | None = None
        self._ocupado = False

        lay = QVBoxLayout(self)
        lay.setContentsMargins(28, 24, 28, 24)
        lay.addWidget(cabecera_modulo(
            "Consultas almacén",
            "Envía una consulta sobre una pieza al grupo de Telegram del almacén."))

        lay.addWidget(QLabel("ID de la pieza", objectName="CardTitulo"))
        fila = QHBoxLayout()
        self.id_pieza = QLineEdit()
        self.id_pieza.setPlaceholderText("El de las plataformas (no el de la base de datos)")
        self.id_pieza.returnPressed.connect(self.buscar)
        self.id_pieza.textEdited.connect(self._id_cambiado)
        fila.addWidget(self.id_pieza, 1)
        self.btn_buscar = Button("Buscar", "secundario", self.buscar)
        fila.addWidget(self.btn_buscar)
        lay.addLayout(fila)

        self.tarjeta = Card("", "")
        self.estado = Badge()
        self.tarjeta.cuerpo.addWidget(self.estado, alignment=Qt.AlignmentFlag.AlignLeft)
        self.tarjeta.hide()
        lay.addWidget(self.tarjeta)

        lay.addSpacing(8)
        lay.addWidget(QLabel("Consulta", objectName="CardTitulo"))
        self.consulta = QPlainTextEdit()
        self.consulta.setPlaceholderText("Qué quieres preguntar al almacén sobre esta pieza")
        self.consulta.setFixedHeight(110)
        self.consulta.textChanged.connect(self._actualizar_boton)
        lay.addWidget(self.consulta)

        acciones = QHBoxLayout()
        acciones.addStretch(1)
        self.btn_enviar = Button("Enviar al almacén", "primario", self.enviar)
        acciones.addWidget(self.btn_enviar)
        lay.addLayout(acciones)

        self.info = InfoBar()
        lay.addWidget(self.info)
        lay.addStretch(1)
        self._actualizar_boton()

    # --- Estado -------------------------------------------------------------
    def _actualizar_boton(self) -> None:
        listo = (self.pieza is not None and bool(self.consulta.toPlainText().strip())
                 and not self._ocupado)
        self.btn_enviar.setEnabled(listo)
        self.btn_buscar.setEnabled(not self._ocupado)

    def _set_ocupado(self, ocupado: bool) -> None:
        self._ocupado = ocupado
        self._actualizar_boton()

    def _id_cambiado(self, _texto: str) -> None:
        # Otra pieza: la ficha anterior ya no vale.
        if self.pieza is not None:
            self.pieza = None
            self.tarjeta.hide()
            self._actualizar_boton()

    def _fallo(self, exc: BaseException) -> None:
        self._set_ocupado(False)
        texto = str(exc) if isinstance(exc, (ValueError, LookupError)) else describir_error(exc)
        self.info.mostrar(texto, "error")

    # --- Buscar -------------------------------------------------------------
    def buscar(self) -> None:
        if self._ocupado:
            return
        id_pieza = service.normalizar_id(self.id_pieza.text())
        if not id_pieza:
            self.info.mostrar("Escribe el ID de la pieza.", "aviso")
            return
        self.pieza = None
        self.tarjeta.hide()
        self._set_ocupado(True)
        self.info.mostrar(f"Buscando la pieza {id_pieza} en el ERP…", "info")
        run_in_thread(service.buscar_pieza, id_pieza, on_ok=self._mostrar_pieza,
                      on_error=self._fallo)

    def _mostrar_pieza(self, pieza: service.PiezaErp) -> None:
        self._set_ocupado(False)
        self.pieza = pieza
        self.tarjeta.titulo.setText(pieza.nombre or "(sin nombre)")
        self.tarjeta.descripcion.setText(
            f"ID {pieza.id_referencia_plataforma}  ·  Ubicación: "
            f"{pieza.ubicacion or service.SIN_UBICACION}")
        self.estado.setText(pieza.estado)
        self.estado.set_tono("ok" if pieza.almacenada else "aviso")
        self.tarjeta.show()
        self.info.hide()
        self._actualizar_boton()
        self.consulta.setFocus()

    # --- Enviar -------------------------------------------------------------
    def enviar(self) -> None:
        consulta = self.consulta.toPlainText().strip()
        if self.pieza is None or not consulta or self._ocupado:
            return
        texto = service.texto_mensaje(self.pieza, consulta)
        if not components.confirmar(self, "Enviar al almacén",
                                    f"¿Enviar este mensaje al grupo del almacén?\n\n{texto}"):
            return
        self._set_ocupado(True)
        self.info.mostrar("Enviando…", "info")
        run_in_thread(service.enviar_consulta, self.pieza, consulta, confirmado=True,
                      on_ok=self._enviado, on_error=self._fallo)

    def _enviado(self, _texto: str) -> None:
        self._set_ocupado(False)
        self.consulta.clear()
        self.info.mostrar("Consulta enviada al grupo del almacén.", "ok")
