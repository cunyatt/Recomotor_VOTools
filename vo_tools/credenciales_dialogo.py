"""Diálogo «Contraseñas» del menú del avatar: a la izquierda las cuentas
(CRM personal y plataformas), a la derecha sus campos. Guardar escribe solo
la cuenta elegida; el CRM se comprueba contra Keycloak antes de guardar."""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QVBoxLayout,
    QWidget,
)

from vo_tools import APP_NOMBRE
from vo_tools import credenciales as cr
from vo_tools.login_crm import validar_credenciales
from vo_tools.ui.components import Button, InfoBar
from vo_tools.workers import run_in_thread

_SIN_CAMBIOS = "•••••• (déjalo en blanco para no cambiarla)"


class DialogoCredenciales(QDialog):
    crm_cambiado = Signal(str)   # usuario nuevo del CRM

    def __init__(self, parent: QWidget | None = None, inicial: str = "crm") -> None:
        super().__init__(parent)
        self.setWindowTitle(f"{APP_NOMBRE} — Contraseñas")
        self.setObjectName("Fondo")
        self.resize(720, 440)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(24, 20, 24, 20)
        lay.addWidget(QLabel("Contraseñas", objectName="TituloModulo"))
        sub = QLabel("Las de las plataformas son cuentas de empresa: cambian solo en este PC.",
                     objectName="Subtitulo")
        sub.setWordWrap(True)
        lay.addWidget(sub)

        cuerpo = QHBoxLayout()
        self.lista = QListWidget()
        self.lista.setFixedWidth(230)
        self.lista.setSpacing(3)
        self.lista.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.lista.setTextElideMode(Qt.TextElideMode.ElideRight)
        for c in cr.CUENTAS:
            item = QListWidgetItem(c.nombre)
            item.setData(Qt.ItemDataRole.UserRole, c.key)
            self.lista.addItem(item)
        cuerpo.addWidget(self.lista)

        panel = QVBoxLayout()
        self.titulo = QLabel(objectName="CardTitulo")
        self.ayuda = QLabel(objectName="TextoSuave")
        self.ayuda.setWordWrap(True)
        self.formulario = QFormLayout()
        self.formulario.setLabelAlignment(Qt.AlignmentFlag.AlignLeft)
        self.aviso = InfoBar()
        self.btn_guardar = Button("Guardar", "primario", self.guardar)
        panel.addWidget(self.titulo)
        panel.addWidget(self.ayuda)
        panel.addLayout(self.formulario)
        panel.addWidget(self.aviso)
        panel.addStretch(1)
        botones = QHBoxLayout()
        botones.addStretch(1)
        botones.addWidget(Button("Cerrar", "secundario", self.reject))
        botones.addWidget(self.btn_guardar)
        panel.addLayout(botones)
        cuerpo.addLayout(panel, 1)
        lay.addLayout(cuerpo, 1)

        self.campos: dict[str, QLineEdit] = {}
        self.lista.currentItemChanged.connect(lambda item, _p: self._mostrar(item))
        self._refrescar_lista()
        fila = next(i for i, c in enumerate(cr.CUENTAS) if c.key == inicial)
        self.lista.setCurrentRow(fila)

    # --- Pintar --------------------------------------------------------------

    @property
    def cuenta(self) -> cr.Cuenta:
        return cr.buscar(self.lista.currentItem().data(Qt.ItemDataRole.UserRole))

    def _refrescar_lista(self) -> None:
        for i, c in enumerate(cr.CUENTAS):
            item = self.lista.item(i)
            ok = cr.configurada(c)
            item.setText(c.nombre if ok else f"{c.nombre} · falta")
            item.setToolTip("" if ok else "Sin configurar en este PC")

    def _mostrar(self, item: QListWidgetItem | None) -> None:
        if item is None:
            return
        cuenta = self.cuenta
        while self.formulario.rowCount():
            self.formulario.removeRow(0)
        self.campos = {}
        datos = cr.leer(cuenta)
        self.titulo.setText(cuenta.nombre + (" (personal)" if cuenta.personal else ""))
        self.ayuda.setText(cuenta.ayuda)
        self.ayuda.setVisible(bool(cuenta.ayuda))
        for campo in cuenta.campos:
            edit = QLineEdit()
            if campo.secreto:
                edit.setEchoMode(QLineEdit.EchoMode.Password)
                edit.setPlaceholderText(_SIN_CAMBIOS if datos.get(campo.clave) else "")
            else:
                edit.setText(str(datos.get(campo.clave) or ""))
            edit.returnPressed.connect(self.guardar)
            self.campos[campo.clave] = edit
            self.formulario.addRow(QLabel(campo.etiqueta, objectName="Etiqueta"), edit)
        self.aviso.hide()

    # --- Guardar -------------------------------------------------------------

    def valores(self) -> dict:
        return {k: e.text() for k, e in self.campos.items()}

    def guardar(self) -> None:
        cuenta = self.cuenta
        try:
            datos = cr.combinar(cuenta, cr.leer(cuenta), self.valores())
        except ValueError as e:
            self.aviso.mostrar(str(e), "aviso")
            return
        if not cuenta.personal:
            self._escribir(cuenta)
            return
        self._ocupado(True)
        self.aviso.mostrar("Comprobando el usuario en el CRM…", "info")
        run_in_thread(validar_credenciales, datos["username"], datos["password"],
                      on_ok=lambda _cid: self._escribir(cuenta),
                      on_error=self._fallo)

    def _escribir(self, cuenta: cr.Cuenta) -> None:
        self._ocupado(False)
        try:
            datos = cr.guardar(cuenta, self.valores())
        except (OSError, ValueError) as e:
            self._fallo(e)
            return
        self._refrescar_lista()
        self._mostrar(self.lista.currentItem())
        self.aviso.mostrar(f"{cuenta.nombre}: guardado.", "ok")
        if cuenta.personal:
            self.crm_cambiado.emit(str(datos.get("username") or ""))

    def _fallo(self, exc: BaseException) -> None:
        self._ocupado(False)
        self.aviso.mostrar(str(exc), "error")

    def _ocupado(self, ocupado: bool) -> None:
        self.btn_guardar.setEnabled(not ocupado)
        self.lista.setEnabled(not ocupado)
