"""Traduce las excepciones del núcleo (``src/``) a un texto claro para la
pantalla. Mismo criterio que ``menu._ejecutar``: si faltan credenciales se
dice qué ``set_Credenciales_*.bat`` hay que ejecutar, nunca un traceback.
"""

from __future__ import annotations

import src.crm.vo_client as vc
import src.marketplaces.ecooparts.client as ec
import src.marketplaces.francecasse.client as fcc
import src.marketplaces.opisto.client as oc
import src.marketplaces.ovoko.client as ovoko
import src.marketplaces.pro.client as pro
import src.marketplaces.ricambipro.client as rp

_SIN_CREDENCIALES: tuple[tuple[type[BaseException], str], ...] = (
    (vc.SinCredencialesVOError, "set_Credenciales_VO.bat"),
    (oc.SinCredencialesOpistoError, "set_Credenciales_Opisto.bat"),
    (ec.SinCredencialesEcoopartsError, "set_Credenciales_Ecooparts.bat"),
    (rp.SinCredencialesRicambiProError, "set_Credenciales_Ricambipro.bat"),
    (fcc.SinCredencialesFranceCasseError, "set_Credenciales_Francecasse.bat"),
    (pro.SinCredencialesProError, "set_Credenciales_Pro.bat"),
    (ovoko.SinCredencialesOvokoError, "set_Credenciales_Ovoko.bat"),
)


def bat_credenciales(exc: BaseException) -> str | None:
    """Nombre del .bat que arregla el error, o None si no es de credenciales."""
    for tipo, bat in _SIN_CREDENCIALES:
        if isinstance(exc, tipo):
            return bat
    return None


def describir_error(exc: BaseException) -> str:
    bat = bat_credenciales(exc)
    if bat:
        return f"{exc}\n\nEjecuta {bat} para configurarlas."
    return f"Ha ocurrido un error inesperado: {exc}"
