"""Traduce las excepciones del núcleo (``src/``) a un texto claro para la
pantalla. Mismo criterio que ``menu._ejecutar``: si faltan credenciales se
dice qué ``set_Credenciales_*.bat`` hay que ejecutar, nunca un traceback.
"""

from __future__ import annotations

import src.crm.vo_client as vc
import recomotor_conectors.marketplaces.ecooparts.client as ec
import recomotor_conectors.marketplaces.francecasse.client as fcc
import recomotor_conectors.marketplaces.opisto.client as oc
import src.marketplaces.ovoko.client as ovoko
import src.marketplaces.pro.client as pro
import src.marketplaces.ricambipro.client as rp
import recomotor_conectors.marketplaces.ebay.client as ebay
import src.mensajeria.telegram as tg
from recomotor_conectors.chats import errores as chats_err
from recomotor_conectors.correo import gmail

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
    if isinstance(exc, tg.SinCredencialesTelegramError):
        return f"{exc}\n\nPonlos en tu avatar → «Contraseñas…» → Telegram (almacén)."
    if isinstance(exc, tg.TelegramError):
        return str(exc)
    if isinstance(exc, ebay.SinCredencialesEbayError):
        return f"{exc}\n\nPonlas en tu avatar → «Contraseñas…» → eBay."
    if isinstance(exc, ebay.EbayError):
        return str(exc)
    if isinstance(exc, chats_err.SinCredencialesChatError):
        return f"{exc}\n\nPonlo en tu avatar → «Contraseñas…»."
    if isinstance(exc, chats_err.ChatConectorError):
        return str(exc)
    if isinstance(exc, gmail.SinClienteGmailError):
        return (f"{exc}\n\nPon el ID y el secreto del cliente OAuth («Aplicación de "
                f"escritorio») en tu avatar → «Contraseñas…» → Gmail.")
    if isinstance(exc, gmail.GmailSinAutorizarError):
        return f"{exc}\n\nPulsa «Conectar Gmail» y entra con {gmail.CUENTA}."
    if isinstance(exc, gmail.GmailError):
        return str(exc)
    bat = bat_credenciales(exc)
    if bat:
        return f"{exc}\n\nEjecuta {bat} para configurarlas."
    return f"Ha ocurrido un error inesperado: {exc}"
