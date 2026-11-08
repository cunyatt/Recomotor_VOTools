"""Ver y cambiar, desde la app, las credenciales guardadas en este PC
(``%APPDATA%\\RecomotorAHK\\``). Sin interfaz: lo usa ``credenciales_dialogo``.

- CRM / VentaOnline: el login PERSONAL (``cred.json``). Se valida contra
  Keycloak antes de guardarlo (``login_crm``).
- Plataformas: las cuentas COMPARTIDAS (``cred_*.json``), con los mismos
  campos que los ``set_Credenciales_*.bat``. Solo cambian en este PC; si
  llega un instalador con un paquete de credenciales más nuevo, lo sustituye.

Una contraseña en blanco al guardar = se deja la que había. Al guardar se
borra la sesión guardada de esa plataforma, para que entre con lo nuevo.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

from src.lib.credencials import appdata_dir


@dataclass(frozen=True)
class Campo:
    clave: str
    etiqueta: str
    secreto: bool = False


@dataclass(frozen=True)
class Cuenta:
    key: str
    nombre: str
    fichero: str
    campos: tuple[Campo, ...]
    sesiones: tuple[str, ...] = ()    # cachés de sesión/token a borrar al guardar
    personal: bool = False
    ayuda: str = ""
    obligatorios: tuple[str, ...] = field(default=())


_USUARIO = Campo("username", "Usuario")
_CONTRASENA = Campo("password", "Contraseña", secreto=True)

CUENTAS: tuple[Cuenta, ...] = (
    Cuenta("crm", "CRM / VentaOnline", "cred.json", (_USUARIO, _CONTRASENA),
           sesiones=("vo_facturas_token_cache.json",), personal=True,
           ayuda="Tu usuario personal (también entra en el ERP). Se comprueba antes de guardar.",
           obligatorios=("username", "password")),
    Cuenta("opisto", "Opisto", "cred_opisto.json",
           (Campo("login", "Login"), _CONTRASENA, Campo("casse_id", "Casse ID"),
            Campo("rest_username", "Usuario API REST"),
            Campo("rest_password", "Contraseña API REST", secreto=True),
            Campo("rest_secret_id", "Secret ID API REST", secreto=True)),
           sesiones=("opisto_vo_facturas_session.json",)),
    Cuenta("ecooparts", "Ecooparts", "cred_ecooparts.json", (_USUARIO, _CONTRASENA),
           sesiones=("ecooparts_session.json",)),
    Cuenta("ricambipro", "RicambiPro", "cred_ricambipro.json", (_USUARIO, _CONTRASENA),
           sesiones=("ricambipro_session.json",)),
    Cuenta("francecasse", "FranceCasse", "cred_francecasse.json",
           (Campo("email", "Email"), _CONTRASENA), sesiones=("francecasse_session.json",)),
    Cuenta("pro", "PRO (Neryus / UWP)", "cred_pro.json",
           (Campo("token", "Token de la URL (pro.mbrev.es/id/<token>/…)", secreto=True),),
           ayuda="El código que va en la dirección de PRO después de /id/."),
    Cuenta("ovoko", "Ovoko", "cred_ovoko.json",
           (_USUARIO, _CONTRASENA, Campo("user_token", "User token", secreto=True))),
    Cuenta("ovoko_web", "Ovoko (chat web)", "cred_ovoko_web.json",
           (Campo("email", "Email de la web"), _CONTRASENA),
           sesiones=("ovoko_web_session.json",),
           ayuda="El correo y la contraseña con los que se entra en recomotor.rrr.lt "
                 "(no es el usuario de la API). Para los chats de Ovoko.",
           obligatorios=("email", "password")),
    Cuenta("recambiofacil", "Recambiofacil (chat web)", "cred_recambiofacil.json",
           (Campo("email", "Email de la web"), _CONTRASENA),
           sesiones=("recambiofacil_sesion.json",),
           ayuda="El correo y la contraseña con los que se entra en recambiofacil.com. "
                 "Para los chats de Recambiofacil.",
           obligatorios=("email", "password")),
    Cuenta("ebay", "eBay", "cred_ebay.json",
           (Campo("app_id", "App ID (Client ID)"),
            Campo("cert_id", "Cert ID (Client Secret)", secreto=True),
            Campo("refresh_token", "Refresh token", secreto=True)),
           ayuda="Las mismas del .env de ebay-refresh-token (EBAY_APP_ID, EBAY_CERT_ID, "
                 "EBAY_REFRESH_TOKEN)."),
    Cuenta("gmail", "Gmail (Google Cloud)", "cred_gmail_cliente.json",
           (Campo("client_id", "ID de cliente OAuth"),
            Campo("client_secret", "Secreto del cliente", secreto=True)),
           sesiones=("cred_gmail_token.json",),
           ayuda="Cliente OAuth «Aplicación de escritorio» del proyecto de Google Cloud. "
                 "Después, en «Cancelaciones», pulsa «Conectar Gmail»."),
    Cuenta("respondio", "respond.io (WhatsApp)", "cred_respondio.json",
           (Campo("token", "Token de la Developer API", secreto=True),
            Campo("space_id", "ID del espacio")),
           ayuda="Solo en este PC (no va en el instalador): da acceso a todos los WhatsApp. "
                 "Se crea en respond.io → Settings → Integrations → Developer API del espacio "
                 "VO (224963).",
           obligatorios=("token",)),
    Cuenta("deepl", "DeepL (traducciones)", "cred_deepl.json",
           (Campo("api_key", "Clave de la API", secreto=True),),
           ayuda="Para traducir los chats. Se saca en deepl.com → Cuenta → Clave de API "
                 "(las del plan gratuito acaban en :fx).",
           obligatorios=("api_key",)),
    Cuenta("telegram", "Telegram (almacén)", "cred_telegram.json",
           (Campo("bot_token", "Token del bot", secreto=True),
            Campo("chat_id", "ID del grupo del almacén")),
           ayuda="El token lo da @BotFather. El ID del grupo es un número negativo "
                 "(p. ej. -100…)."),
)


def buscar(key: str) -> Cuenta:
    return next(c for c in CUENTAS if c.key == key)


def _ruta(cuenta: Cuenta, directorio: Path | None = None) -> Path:
    return (directorio or appdata_dir()) / cuenta.fichero


def leer(cuenta: Cuenta, directorio: Path | None = None) -> dict:
    ruta = _ruta(cuenta, directorio)
    try:
        datos = json.loads(ruta.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return {}
    return datos if isinstance(datos, dict) else {}


def configurada(cuenta: Cuenta, directorio: Path | None = None) -> bool:
    datos = leer(cuenta, directorio)
    return any(str(datos.get(c.clave) or "").strip() for c in cuenta.campos)


def combinar(cuenta: Cuenta, anteriores: dict, nuevos: dict) -> dict:
    """Lo que se guarda: los campos visibles nuevos; un secreto en blanco
    conserva el anterior; las claves que la app no conoce se respetan."""
    resultado = dict(anteriores)
    for c in cuenta.campos:
        valor = str(nuevos.get(c.clave, "")).strip()
        if c.secreto and not valor:
            continue
        resultado[c.clave] = valor
    faltan = [c.etiqueta for c in cuenta.campos
              if c.clave in cuenta.obligatorios and not str(resultado.get(c.clave) or "")]
    if faltan:
        raise ValueError("Falta: " + ", ".join(faltan))
    return resultado


def guardar(cuenta: Cuenta, nuevos: dict, directorio: Path | None = None) -> dict:
    """Escribe el JSON (UTF-8 sin BOM, como los .bat) y borra la sesión."""
    datos = combinar(cuenta, leer(cuenta, directorio), nuevos)
    base = directorio or appdata_dir()
    _ruta(cuenta, base).write_text(json.dumps(datos, ensure_ascii=False, indent=2),
                                   encoding="utf-8")
    for nombre in cuenta.sesiones:
        try:
            (base / nombre).unlink(missing_ok=True)
        except OSError:
            pass
    return datos
