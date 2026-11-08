"""Visor de imágenes de VOTools (08/11/2026): sin navegador."""

from PySide6.QtCore import QUrl
from PySide6.QtGui import QColor, QPixmap

from vo_tools.ui import visor as vs


def _foto(tmp_path, nombre, ancho=2000, alto=1000):
    pm = QPixmap(ancho, alto)
    pm.fill(QColor("red"))
    ruta = tmp_path / nombre
    assert pm.save(str(ruta))
    return str(ruta)


def test_se_abre_ajustada_hace_zoom_y_pasa_fotos(qapp, tmp_path):
    rutas = [_foto(tmp_path, "a.png"), _foto(tmp_path, "b.png", 400, 300),
             str(tmp_path / "no_existe.png")]
    v = vs.VisorImagenes(rutas, 1)
    v.resize(800, 600)
    assert len(v.rutas) == 2 and v.indice == 1           # la que no existe, fuera
    v.mover(-1)
    assert v.indice == 0 and v.zoom < 1                  # 2000 px no cabe: ajustada
    antes = v.zoom
    v.acercar()
    assert v.zoom > antes and not v.ajustada
    v.tamano_real()
    assert v.zoom == 1 and v.imagen.pixmap().width() == 2000
    v.alejar()
    assert v.zoom < 1
    v.mover(1)
    v.mover(1)
    assert v.indice == 0                                  # da la vuelta
    assert "1 / 2" in v.posicion.text()


def test_sin_imagenes_no_abre_nada(qapp, tmp_path):
    assert vs.mostrar_imagenes(None, [str(tmp_path / "x.png")]) is None


def test_fotos_de_la_pieza_en_el_visor(qapp, tmp_path, monkeypatch):
    from vo_tools.chats import pieza as pz
    abiertos, externos = [], []
    monkeypatch.setattr(vs, "mostrar_imagenes", lambda p, r, i, t: abiertos.append((r, i, t)))
    monkeypatch.setattr(pz.QDesktopServices, "openUrl", externos.append)
    w = pz.PiezaWidget()
    w.id_pieza = "560557"
    uno = _foto(tmp_path, "560557_1.png", 60, 40)
    w.datos = {"pieza": {}, "fotos": [("https://s3/1.jpg", uno), ("https://s3/2.jpg", "")]}
    w._clic_foto(QUrl("https://s3/1.jpg"))
    assert abiertos == [([uno], 0, "Pieza 560557")]
    w._clic_foto(QUrl("https://s3/2.jpg"))                # no se pudo bajar: fuera
    assert externos == [QUrl("https://s3/2.jpg")]


def test_con_zoom_se_arrastra_la_imagen(qapp, tmp_path):
    from PySide6.QtCore import QPointF, Qt
    from PySide6.QtGui import QMouseEvent
    v = vs.VisorImagenes([_foto(tmp_path, "g.png", 3000, 2000)])
    v.resize(800, 600)
    v.show()
    qapp.processEvents()
    v.ajustar()
    assert not v.area.se_puede_mover()                     # ajustada: no hay nada que mover
    v.tamano_real()
    qapp.processEvents()
    assert v.area.se_puede_mover()
    assert v.area.viewport().cursor().shape() == Qt.CursorShape.OpenHandCursor
    h, vv = v.area.horizontalScrollBar(), v.area.verticalScrollBar()
    h.setValue(500)
    vv.setValue(500)

    def raton(tipo, x, y):
        return QMouseEvent(tipo, QPointF(x, y), QPointF(x, y), Qt.MouseButton.LeftButton,
                           Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)

    v.area.mousePressEvent(raton(QMouseEvent.Type.MouseButtonPress, 300, 300))
    assert v.area.viewport().cursor().shape() == Qt.CursorShape.ClosedHandCursor
    v.area.mouseMoveEvent(raton(QMouseEvent.Type.MouseMove, 200, 250))   # arrastra a la izquierda/arriba
    assert (h.value(), vv.value()) == (600, 550)
    v.area.mouseReleaseEvent(raton(QMouseEvent.Type.MouseButtonRelease, 200, 250))
    assert v.area.viewport().cursor().shape() == Qt.CursorShape.OpenHandCursor
    v.close()
