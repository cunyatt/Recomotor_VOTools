# Módulo «Chats»: bandeja única de conversaciones con clientes

Todas las conversaciones con clientes en una pantalla de VOTools: lista con
filtros (plataforma, pendiente / respondida, búsqueda), hilo y respuesta.
Sin servidor: cada PC llama a las API por su cuenta y guarda una caché local.

Estado (07/11/2026): **solo en desarrollo** (`edicion.MODULOS_FUERA_DEL_INSTALADOR`)
mientras lo prueba Marc. Se actualiza solo cada 5 minutos con la pantalla abierta.

## Plataformas

| Plataforma | Cómo | Leer | Responder | Estado |
|---|---|---|---|---|
| eBay | Trading API (GetMyMessages + AddMemberMessageRTQ) | Sí | Sí | Lectura y envío probados de verdad. Solo se ven las pendientes. |
| WhatsApp (respond.io) | Developer API v2 (+ Google Drive para archivos) | Sí | Sí | Lectura, envío de texto y de archivos probados de verdad. |
| WhatsApp Web | Web oficial incrustada (pestaña) | — | — | Se usa como en Chrome. |

## Configuración (avatar → «Contraseñas…»)

| Cuenta | Fichero en `%APPDATA%\RecomotorAHK\` | Campos | ¿En el instalador? |
|---|---|---|---|
| eBay | `cred_ebay.json` | `app_id`, `cert_id`, `refresh_token`; opcional `usuario` (nuestro usuario de eBay; si falta se deduce) | Sí (cuenta compartida) |
| respond.io (WhatsApp) | `cred_respondio.json` | `token` (Developer API), `space_id` (224963 = VO) | **No**: cada PC a mano (da acceso a todos los WhatsApp) |

Otros ficheros locales: `chats_cache.json` (caché, se puede borrar; retención 90 días,
sin el JSON original de las API) y `whatsapp_web\` (sesión de WhatsApp Web).

## Reglas

- Nunca se envía nada sin pulsar «Enviar» y confirmar. Lo escrito queda como borrador.
- Antes de enviar se vuelve a leer el hilo: si otra persona ha respondido desde que se
  abrió, se avisa y hay que confirmar otra vez.
- Ninguna credencial en errores ni en la caché.

## Pendiente de confirmar contra la API real

- respond.io: enlace `app.respond.io/space/<espacio>/inbox/<contacto>` y primer envío real.
  Ya comprobado (07/11/2026): conversaciones abiertas = filtro `status isEqualTo open|pending`
  (no documentado, pero la API lo valida; «con asignado» se dejaba 13 de 28); los mensajes
  entrantes no traen fecha: se estima con los vecinos y la del último entrante es exacta.
- eBay: se usa SOLO la Trading API (decisión 07/11/2026): la Commerce Message API REST daba datos
  parados (última conversación 01:16 UTC, sin una pregunta de las 16:32). Conversación = comprador +
  anuncio; texto sacado del HTML (`id="UserInputtedText"`); pendiente = último mensaje del comprador
  sin `Replied`. Envío con `AddMemberMessageRTQ` confirmado de verdad desde VOTools.
- Instalador: `VOTools.spec` excluye Qt WebEngine; para repartir el módulo con WhatsApp Web
  hay que quitarlo de `excludes` (el .exe crece).

## Añadir una plataforma

Desde el 10/11/2026 los conectores (`recomotor_conectors.chats`, los clientes de sesión de
eBay/Ecooparts/Opisto/FranceCasse, `correo.gmail`, `credencials` y `anonimizar`) viven en el
repo privado `cunyatt/recomotor-conectors`, compartido con la safata de xats. Los cambios se
hacen allí con una etiqueta `vX.Y.Z` y luego se sube la versión en `requirements.txt`.
Para desarrollar: `pip install -e ../recomotor-conectors --config-settings editable_mode=compat`
(`compat` para que PyInstaller lo vea al compilar).

1. En recomotor-conectors, `recomotor_conectors/chats/<plataforma>.py` con una clase que cumpla
   `ConectorChat` (`recomotor_conectors/chats/modelo.py`): `clave`, `nombre`, `capacidades`, `conversaciones(cli, desde)`,
   `mensajes(cli, conv)`, `responder(cli, conv, texto)`. Si la plataforma da siempre la
   lista completa de abiertas, `instantanea = True`.
2. Si faltan credenciales, lanzar `SinCredencialesChatError`; los demás fallos,
   `ChatConectorError` sin secretos en el texto.
3. Añadirla en `vo_tools/chats/service.py::_fabricas` y su nombre en
   `vo_tools/chats/widget.py::_NOMBRE_PLATAFORMA`.
4. Credenciales: entrada en `vo_tools/credenciales.py` (y en `FICHEROS_COMPARTIDOS` de
   `credenciales_bundle.py` solo si es una cuenta de empresa que puede ir en el instalador).
5. Pruebas en `tests/test_chats_conectores.py` con `httpx.MockTransport`, sin red.
6. Nada de campos inventados: primero documentación oficial o una captura real.

## Fase 2: portales sin API pública de mensajes

Lo que se sabe hoy. Siguiente paso de cada uno: buscar documentación oficial; si no hay,
capturar (F12 / mitmproxy) cómo la web lee y envía los mensajes y revisar sus condiciones
de uso antes de automatizar. Si solo avisan por correo, conector de Gmail (ya existe
`recomotor_conectors.correo.gmail`) en modo lectura con enlace al portal.

| Portal | Qué se sabe | Siguiente paso |
|---|---|---|
| RecambioFácil | RecomotorTools lee sus mensajes con la sesión de su web. Sus avisos de anulación llegan a Gmail. | Captura del buzón de mensajes de su web. |
| Ecooparts | Igual que RF en RecomotorTools (web, `curl_cffi`). | Captura. |
| Opisto | RecomotorTools lee mensajes de Opisto (API oficial según su documento). | Revisar la API de Opisto que ya usamos y la app Opisto Connect. |
| Ovoko | La API pública (`api.rrr.lt/docs`) cubre pedidos, devoluciones y stock. | Revisar si tiene mensajes; si no, captura. |
| FranceCasse | Solo web (`pro.francecasse.fr`). | Ver si hay mensajería en el portal. |
| B-Parts | Preguntas por correo (Intercom) y WhatsApp. | Fuera de esta fase. |
