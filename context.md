# OpistoVO_Facturas — Context

## Propòsit

CLI standalone per a l'equip de VentaOnline (VO) que automatitza dos fluxos:

1. **Subir factura**: busca la factura a VentaOnline, descarrega el PDF, el puja a Opisto i marca el pedido com `CommandeTraitee`.
2. **Marcar enviado**: busca el seguiment (transportista/nº) a VO i actualitza l'estat del pedido a Opisto via API REST.

Dirigit a usuaris no tècnics — s'obre amb doble clic a `Iniciar.bat`.

---

## Estructura de fitxers

```
OpistoVO_Facturas/
├── cli.py                                ← Entry point CLI (argparse + main)
├── menu.py                               ← Menú interactiu (6 opcions). Entry point usuaris finals.
├── subir_facturas.py                     ← Shim: re-exporta cli.main (compatibilitat .bat)
├── ecooparts_client.py                   ← Shim: re-exporta src/marketplaces/ecooparts/client
├── opisto_client.py                      ← Shim: re-exporta src/marketplaces/opisto/client
├── vo_client.py                          ← Shim: re-exporta src/crm/vo_client
├── src/
│   ├── lib/
│   │   ├── credencials.py               ← appdata_dir(), leer_json() compartits
│   │   └── marketplace.py              ← Protocol MarketplaceClient + PedidoInfo
│   ├── crm/
│   │   └── vo_client.py                ← Client VentaOnline (REST/Keycloak)
│   ├── marketplaces/
│   │   ├── opisto/client.py            ← Client Opisto (WCF/XML + REST)
│   │   └── ecooparts/client.py         ← Client Ecooparts (curl-cffi/PHPSESSID)
│   └── flujos/
│       ├── subir_factura.py            ← cmd_listar, cmd_subir, cmd_subir_todas, cmd_inspeccionar_vo
│       └── marcar_enviado.py           ← cmd_marcar_enviado, cmd_marcar_enviado_ecooparts, run()
└── tests/
    └── test_ecooparts_client.py        ← 41 tests unitaris (httpx mock, cap escriptura real)
```

**Shims d'arrel**: els fitxers `ecooparts_client.py`, `opisto_client.py`, `vo_client.py` i `subir_facturas.py` a l'arrel re-exporten el codi real de `src/`. Existeixen per compatibilitat amb `.bat` existents i imports externs. El codi real és sempre a `src/`.

### Protocol MarketplaceClient (`src/lib/marketplace.py`)

```python
@runtime_checkable
class MarketplaceClient(Protocol):
    def buscar_pedido(self, codigo_pedido: str) -> PedidoInfo: ...
    def marcar_enviado(self, pedido: PedidoInfo, envio: dict, *, dry_run: bool) -> None: ...
```

### `src/flujos/marcar_enviado.run()` — dispatcher genèric

```python
def run(codigo_pedido, plataforma, *, casse_id_arg=None, dry_run=False) -> int:
    # plataforma: "ecooparts" | "opisto"
```

### Checklist per afegir una plataforma nova

1. Crear `src/marketplaces/<nom>/client.py` (implementa `MarketplaceClient`)
2. Definir regex de validació, `ESTAT_ENVIABLE`, `ESTAT_JA_ENVIAT`
3. Afegir credencials a `src/lib/credencials.py` i script `.ps1` a `scripts/`
4. Afegir cas a `src/flujos/marcar_enviado.run()`
5. Afegir opció a `menu.py` i subcomanda a `cli.py`
6. Escriure `tests/test_<nom>_client.py`

---

## APIs externes

### Opisto WCF (facturas)
- Base: `https://api-360.opisto.com/3.12.0.0/api/Operation/{OperationName}`
- Auth: `POST https://api-auth.opisto.com/api/authenticate/login` → `accessToken`
- Protocol: XML `MainServiceRequest` / `DataContractSerializer` (.NET)
- Operacions usades: `GetOrderIndicators`, `ResetOrderIndicatorsCache`, `GetCommandesForSpecificSearch`, `GetCommandesById`, `GetCommandesByIdVerrou`, `AddCommandeInvoice`, `AlterCommande`, `SendMailJetEtatColis`

### Opisto REST (marcar enviado)
- Base: `https://api.opisto.pro/api/v1.0`
- Auth: `POST https://auth-api.opisto.pro/api/v1.0/Auth` → `accessToken` (header `token:`, no `Bearer`)
- Operació: `POST /orders/{order_id}/status` amb `externalId/shippingStatus/carrierName/trackingNumber`
- `shippingStatus`: 3=enviado, 5=cancelado

### VentaOnline CRM
- Base: `https://api.ventaonline.recomotor.com/api`
- Auth: Keycloak password grant, `https://accounts.recomotor.com/...`, `client_id="vo"` amb fallback `"crm"`
- Endpoints: `GET /ventas?search={pedido}`, `GET /facturas/generate_pdf/{id}`, `GET /envios?search={telefono}`
- PDF: URL S3 firmada (sense headers addicionals — S3 rebutjaria headers no firmats)

---

## Credencials i fitxers de sessió

Tots a `%APPDATA%\RecomotorAHK\`:

| Fitxer | Contingut | Qui l'escriu |
|---|---|---|
| `cred_opisto.json` | `login`, `password`, `casse_id`, `rest_secret_id`, `rest_username`, `rest_password` | `set_Credenciales_Opisto.bat` |
| `cred.json` | `username`, `password` (credencials VO/CRM) | `set_Credenciales_VO.bat` o RecomotorTools |
| `cred_ecooparts.json` | `username`, `password` (opcionals: `phpsessid`) | `set_Credenciales_Ecooparts.bat` |
| `opisto_vo_facturas_session.json` | Token WCF cachejat (separat del de RecomotorTools) | `opisto_client.py` |
| `vo_facturas_token_cache.json` | Token VO cachejat amb `expires_at` (separat del de RecomotorTools) | `vo_client.py` |
| `ecooparts_session.json` | PHPSESSID cachejat, validat contra data.php | `ecooparts_client.py` |

**casse_id per defecte: 6245** (confirmat real).

---

## Flux "subir factura" (detall tècnic)

```
GetCommandesById → comprova Statut=="Commande"
GET /ventas → busca venta per codi pedido
GET /facturas/generate_pdf/{id} → URL S3
GET {url S3} → PDF bytes (client net, sense headers VO)
AddCommandeInvoice → puja PDF, rep DuplicateInvoiceId
mutar_commande_para_factura → copia deep del Commande + 4 canvis:
  1. Afegeix <DuplicateInvoiceId>
  2. Afegeix <FraisContreRemb> (copiat de LstPiece[0].Casse.FraisContreRemboursement)
  3. Canvia <Statut> "Commande" → "CommandeTraitee"  ← IRREVERSIBLE
  4. Afegeix entrada a LstFichiers (FileName="Factura.pdf", FileType="Invoice")
AlterCommande → confirma
GetCommandesById → rellegeix per confirmar Statut=="CommandeTraitee"
```

**Ordre alfabètic DataContractSerializer**: els camps nous (`DuplicateInvoiceId`, `FraisContreRemb`) s'insereixen en la seva posició alfabètica exacta entre els germans (`_insertar_en_orden_alfabetico`). Excepció: `Id` sempre va primer (namespace diferent).

**z:Id centinela**: els envoltoris nous usen z:Id ≥ 900000 per evitar col·lisió amb els z:Id del subàrbre real (fins a ~353 en el pedido d'exemple).

**GetCommandesByIdVerrou vs GetCommandesById**: `GetCommandesByIdVerrou` retorna objecte degradat (sense Id/Statut/Client) si es crida dues vegades seguides sobre el mateix pedido en poc temps (confirmat real 15/09/2026). Tot el codi usa `GetCommandesById` (operation_id=5, 2 args), que sempre funciona.

---

## Flux "marcar enviado" (detall tècnic)

```
GET /ventas → busca per order_id
extraer_datos_seguimiento_de_venta → transportista (id 39=DHL, 28=DB Schenker)
  si carrier desconegut → GET /envios?search={telefon} → millor EVO-N (major = més recent)
auth_opisto_pro → token REST
POST /api/v1.0/orders/{order_id}/status (shippingStatus=3)
```

**Cancelació**: si hi ha UNA sola venta i `es_devolucion` no és buit → `shippingStatus=5`. Si n'hi ha més d'una, hi ha reemplaç, no es cancel·la.

---

## Standalone vs RecomotorTools

- **No importa res de RecomotorTools** — instrucció explícita del projecte.
- Llegeix els **mateixos fitxers de credencials** (`cred.json`, `cred_opisto.json`) però usa cachés de sessió pròpies.
- La lògica de WCF és un subconjunt del que ja hi ha a `recomotor_tools/opisto_devoluciones/service.py` (GetCommandesById, envoltoris XML) però replicada, no reutilitzada.

---

## Consideracions de seguretat / irreversibilitat

- `AlterCommande` (canvi Statut→CommandeTraitee) és **irreversible** — no hi ha sandbox d'Opisto.
- `actualizar_estado_enviado_pro` (shippingStatus=3/5) és **irreversible**.
- Totes les accions d'escriptura demanen confirmar escrivint `"SI"` explícitament.
- `mutar_commande_para_factura` lança `AlterCommandeInseguroError` si no troba els punts d'ancoratge esperats, i `PedidoYaTramitadoError` si Statut != "Commande" — mai processa un pedido dues vegades.
- Mode `--dry-run` disponible a `subir` i `marcar-enviado`: construeix tot però no escriu res.

---

## Flux "marcar enviado en Ecooparts" (detall tècnic)

```
Validar codi ^EP\d+$
GET /ventas?search=<codi_EP> → extraer_datos_seguimiento_de_venta
  (fallback /envios si carrier desconegut — idèntic al flux Opisto)
buscar_pedido(codi_EP) → Ecooparts phpGrid → PedidoEcooparts
  comprovar idestado == 2 (Pagado); 3 = ja enviat; 1/4 = avortar
tracking_url_per_id(transportista_id, tracking) → URL seguiment
POST /ajax/aj_pedidos.php → idestado=3  ← IRREVERSIBLE
```

**Clau d'enllaç**: el codi EP (`EP14320423505`) és idèntic entre els dos sistemes — és `referencia` al grid d'Ecooparts i el terme de cerca al CRM (`GET /ventas?search=EP...`). Mai usar `idpedido` numèric intern d'Ecooparts per cercar al CRM.

---

## Ecooparts

### Autenticació (PHPSESSID)
- Base: `https://ecooparts.com`
- Auth: cookie de sessió `PHPSESSID` (PHP nativa, sense token addicional)
- **Cloudflare**: el backoffice és protegit per Cloudflare Bot Management. `httpx` rep 403. Cal `curl-cffi` amb `impersonate="chrome"` per bypassar el TLS fingerprinting.
- **Login**: `POST /ajax/aj_login_usuario.php` (`usuario=<u>&contrasena=<p>&`) amb `x-requested-with: XMLHttpRequest`, `Referer: /backoffice/`, `Origin: https://ecooparts.com`. Resposta èxit: text conté `&usuario=<NOM>`. curl-cffi gestiona el PHPSESSID al jar automàticament; no cal GET previ.
- **Inicialització phpGrid**: `GET /backoffice/?pag=ped&case=wt` **obligatori** just després del login. phpGrid guarda el SQL base del grid `pedido` a la sessió PHP quan es renderitza aquesta pàgina. Sense aquesta crida, `data.php` retorna `PHPGRID_ERROR` amb "Sintaxis incorrecta cerca de la palabra clave ORDER/WHERE" per a qualsevol consulta.
- **Validació sessió**: `GET /phpgrid75/data.php` → JSON = vàlida i grid llest; `PHPGRID_ERROR` (text que comença per `PHPGRID_ERROR`) = autenticat però grid no inicialitzat (sessió vàlida); HTML de login = caducada.
- **Caché**: `%APPDATA%\RecomotorAHK\ecooparts_session.json`
- **Credencials**: `%APPDATA%\RecomotorAHK\cred_ecooparts.json` → `{"username", "password"}` (opcionalment `"phpsessid"` per forçar sessió del navegador)
- **Client**: `ec.make_client(timeout)` retorna `curl_cffi.requests.Session(impersonate="chrome")`. Usar com a context manager separat del client httpx que s'usa per al CRM VO.
- **Cookies**: el jar de la sessió curl-cffi gestiona el PHPSESSID automàticament (no s'injecten headers `Cookie:` explícits). Per sessions carregades de caché, `cookies.set("PHPSESSID", val, domain="ecooparts.com")` les posa al jar.

### Buscar pedido (phpGrid/jqGrid)
- `GET /phpgrid75/data.php?dt=json&gn=pedido&_search=true&rows=25&page=1&sidx=fecha2&sord=desc&filters={"groupOp":"AND","rules":[{"field":"referencia","op":"eq","data":"EP..."}]}`
- Header: `x-requested-with: XMLHttpRequest`
- Resposta: `{"rows":[{"id":<idpedido>,"cell":[...]}], "records":N}`
- Si retorna `PHPGRID_ERROR`: fer `GET /backoffice/?pag=ped&case=wt` i reintentar una vegada.
- `cell` pot ser llista o dict per nom de camp (el codi filtra en local per codi EP exacte com a defensa)
- Ordre de `cell` (llista): 0=idpedido, 1=referencia, 2=fecha_alta, 3=fecha2, 4=empresa, 5=idestado, 6=pago, 15=total
- **La graella `pag=ped` filtra per `idestado=2` (Pagado) al costat del servidor** — pedidos Enviats (3) no hi apareixen.

### Guardar seguiment
- `POST /ajax/aj_pedidos.php` (multipart/form-data)
  - `idpedi=<idpedido>` (id numèric intern, NO el codi EP)
  - `idestado=3`
  - `transenvvennom=<nom_transportista>` (cometes simples eliminades com fa JS)
  - `transenvventracnum=<num_seguiment>`
  - `transenvventracurl=<url_seguiment_o_buit>`
- Resposta èxit: text literal `"ok"`

### Estats (idestado)
| id | Nom |
|---|---|
| 1 | Pendiente de pago |
| 2 | Pagado |
| 3 | Enviado |
| 4 | Cancelado |

### URLs de seguiment per transportista (confirmades real 17/09/2026)
| transportista_id | Nom | URL template |
|---|---|---|
| 22 | DHL (Parcel) | `https://clientesparcel.dhl.es/LiveTracking/ModificarEnvio/{tracking}` |
| 39 | DHL (Express) | `https://mydhl.express.dhl/es/es/tracking.html#/results?id={tracking}` |
| 28 | DB Schenker (DSV) | `https://www.dsv.com/mydsv/tracking-public/?refNumber={tracking}` |

Ambdós DHL (22 i 39) s'envien a Ecooparts amb el nom `"DHL"`. Les URLs de seguiment es generen per `tracking_url_per_id(transportista_id, tracking)` — preferir sobre `tracking_url_per_transportista` (nom) quan el id és disponible.

### Fitxers de sessió/credencials Ecooparts
| Fitxer | Contingut |
|---|---|
| `cred_ecooparts.json` | `username`, `password` (opcionals: `phpsessid`) |
| `ecooparts_session.json` | `phpsessid` cachejat |

### Credencials i BOM
Tots els `.ps1` (`set_Credenciales_*.bat`) escriuen JSON sense BOM (`UTF8Encoding($false)`). `_leer_json` llegeix amb `utf-8-sig` primer (accepta amb i sense BOM) i prova `utf-16`, `utf-8`, `latin-1` com a fallback.

---

## Ecooparts › Rotura de stock

### Modes de processament (`cmd_marcar_enviado_ecooparts`)

| Mode | Condició | Acció Ecooparts |
|---|---|---|
| `enviado_normal` | Sense es_devolucion ni incidència fallo_stock | `aj_pedidos.php` (idestado=3) |
| `rotura_total` | DVO a `/devolucions` o incidència tipo_id=5 cobreix totes les peces | `aj_add_producto_devolucion.php` × N peces; sense transport |
| `rotura_parcial` | CVO a `/devolucions` o incidència tipo_id=5 parcial | `aj_add_producto_devolucion.php` × peces cancel·lades + `aj_pedidos.php` per les restants |

**Decisió de mode** (`_decidir_mode_ecooparts`):
- `es_devolucion` no buit → `/devolucions?search=<EP>` → DVO=total, CVO=parcial
- `es_devolucion` buit → `/incidencias?search=<EP>&seccion=finanzas`, filtra per `venta_id`; `tipo_incidencia_id==5` = fallo_stock; step 42 "Se envia alternativa" → `AlternativaExistenteError` (fallback a enviado_normal)

### Endpoints nous usats

| Endpoint | Mètode | Descripció |
|---|---|---|
| `/backoffice/?pag=vpe&idped=<id>` | GET | HTML amb peces: `data-refprod` (id_producto) i `data-codi` (codi EP) |
| `/backoffice/?pag=cpd&idped=<id>&idprod=<id>` | GET | HTML amb `<input name="idvend" value="...">` |
| `/ajax/aj_add_producto_devolucion.php` | POST | IRREVERSIBLE: crea sol·licitud de devolució per peça |
| `/devoluciones?search=<EP>` | GET (CRM) | Devolucions del pedido (DVO/CVO) |
| `/incidencias?search=<EP>&seccion=finanzas` | GET (CRM) | Incidències filtrades per venta_id |

**`aj_add_producto_devolucion.php` payload**: `idped` + `idprod` en base64, `type=7`, `idvend`. Resposta èxit: HTTP 200 + cos buit. Error: cos "ERROR".

### Nous tipus a `src/crm/vo_client.py`
`PiezaDevolucion`, `Devolucion`, `IncidenciaStep`, `Incidencia` — obtinguts via `obtener_devoluciones()` i `obtener_incidencias()`.

### Nous tipus/funcions a `src/marketplaces/ecooparts/client.py`
- `PedidoEcooparts.extra: dict` — conté `piezas` (codi→id_producto) omplert per `buscar_pedido` via `obtener_piezas_vpe`
- `SesionEcooparts._idvend_cache: dict[str, str]` — caché per sessió
- `RoturaStockError` — error d'`aj_add_producto_devolucion.php`
- `_extract_input_value(html, name)`, `obtener_piezas_vpe`, `obtener_idvend`, `marcar_rotura_stock`, `marcar_sin_transporte`

### Log d'auditoria
`%APPDATA%\RecomotorAHK\ecooparts_audit.jsonl` — una línia JSONL per acció de rotura (ts, accio, pedido, peces_ok, resultat).

### Tests
`tests/test_rotura_stock.py` — 26 tests. Fixtures anonimitzades a `tests/fixtures/`.

---

## Dependències

```
httpx>=0.27        (clients Opisto, VentaOnline)
curl-cffi>=0.16    (client Ecooparts — Chrome TLS impersonation per bypassar Cloudflare)
Python stdlib: xml.etree.ElementTree, json, dataclasses, pathlib, base64, uuid, copy
```
