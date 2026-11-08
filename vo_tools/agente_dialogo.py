"""Ventana del admin para el asistente de respuestas (avatar → «Asistente de
respuestas…»; solo la ve el usuario admin de ``agente_config.ADMINS``).

Clave de la API, modelo, activar/desactivar para todos e instrucciones. «Guardar
para todos» lo publica en ``VOTools_Memory/agente/`` de Drive: los demás PCs lo
cogen en su próxima sincronización (cada 10 minutos).
"""

from __future__ import annotations

from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QVBoxLayout,
    QWidget,
)

from src.ia import agente_config
from vo_tools.errores import describir_error
from vo_tools.ui.components import Button, InfoBar
from vo_tools.workers import run_in_thread

NOMBRES_MODELO = {
    "claude-sonnet-5-5": "Claude Sonnet 5.5 — rápido y buena calidad (recomendado)",
    "claude-opus-5-5": "Claude Opus 5.5 — el más capaz, más lento y caro",
    "claude-haiku-5-5": "Claude Haiku 5.5 — el más barato, respuestas más simples",
}


class DialogoAsistente(QDialog):
    def __init__(self, usuario: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Asistente de respuestas")
        self.resize(760, 680)
        self.usuario = usuario
        self.actual = agente_config.leer()
        lay = QVBoxLayout(self)
        lay.setSpacing(10)

        lay.addWidget(QLabel("Lo que guardes aquí vale para todos los PCs de la oficina.",
                             objectName="TextoSuave"))
        self.chk_activo = QCheckBox("Asistente activado (botón «✨ Sugerir respuesta» en Chats)")
        self.chk_activo.setChecked(self.actual.activo)
        lay.addWidget(self.chk_activo)

        lay.addWidget(QLabel("Modelo", objectName="Etiqueta"))
        self.cmb_modelo = QComboBox()
        for modelo in agente_config.MODELOS:
            self.cmb_modelo.addItem(NOMBRES_MODELO.get(modelo, modelo), modelo)
        indice = self.cmb_modelo.findData(self.actual.modelo)
        self.cmb_modelo.setCurrentIndex(max(indice, 0))
        lay.addWidget(self.cmb_modelo)

        lay.addWidget(QLabel("Clave de la API de Claude", objectName="Etiqueta"))
        self.txt_clave = QLineEdit()
        self.txt_clave.setEchoMode(QLineEdit.EchoMode.Password)
        self.txt_clave.setPlaceholderText(
            "Guardada: déjala vacía para no cambiarla" if self.actual.clave
            else "sk-ant-… (mejor una clave con límite de gasto mensual)")
        lay.addWidget(self.txt_clave)

        lay.addWidget(QLabel("Instrucciones (tono, normas y lo que nunca se dice)",
                             objectName="Etiqueta"))
        self.txt_instrucciones = QPlainTextEdit(agente_config.instrucciones())
        lay.addWidget(self.txt_instrucciones, 1)
        aviso = QLabel("Las líneas «<!-- COMPLETAR … -->» son huecos por rellenar: "
                       "mientras estén, el asistente no usa esos datos.", objectName="TextoSuave")
        aviso.setWordWrap(True)
        lay.addWidget(aviso)

        self.info = InfoBar()
        lay.addWidget(self.info)
        if self.actual.actualizado:
            self.info.mostrar(f"Última vez guardado: {self.actual.actualizado[:16].replace('T', ' ')}"
                              + (f" por {self.actual.por}" if self.actual.por else ""), "neutro")

        botones = QHBoxLayout()
        self.btn_probar = Button("Probar conexión", "secundario", self.probar)
        botones.addWidget(self.btn_probar)
        botones.addStretch(1)
        botones.addWidget(Button("Cancelar", "secundario", self.reject))
        self.btn_guardar = Button("Guardar para todos", "primario", self.guardar)
        botones.addWidget(self.btn_guardar)
        lay.addLayout(botones)

    def config(self) -> agente_config.Config:
        return agente_config.nueva(self.cmb_modelo.currentData(), self.chk_activo.isChecked(),
                                   self.txt_clave.text(), self.usuario, self.actual)

    def _ocupado(self, si: bool) -> None:
        self.btn_probar.setEnabled(not si)
        self.btn_guardar.setEnabled(not si)

    def probar(self) -> None:
        from src.ia import sugerir
        self._ocupado(True)
        self.info.mostrar("Probando la conexión con la API de Claude…", "info")
        run_in_thread(sugerir.probar, self.config(), on_ok=self._probado, on_error=self._fallo)

    def _probado(self, texto: str) -> None:
        self._ocupado(False)
        self.info.mostrar(f"Conexión correcta ({texto}).", "ok")

    def guardar(self) -> None:
        from src.ia import drive_datos
        cfg = self.config()
        if cfg.activo and not cfg.clave:
            self.info.mostrar("Para activarlo hace falta la clave de la API.", "error")
            return
        self._ocupado(True)
        self.info.mostrar("Guardando en Google Drive…", "info")
        run_in_thread(drive_datos.publicar_agente_ahora, cfg, self.txt_instrucciones.toPlainText(),
                      on_ok=lambda _r: self._guardado(), on_error=self._fallo)

    def _guardado(self) -> None:
        self._ocupado(False)
        self.accept()

    def _fallo(self, exc: BaseException) -> None:
        self._ocupado(False)
        self.info.mostrar(str(exc) if type(exc).__name__ in ("SugerirError", "DriveDatosError")
                          else describir_error(exc), "error")
