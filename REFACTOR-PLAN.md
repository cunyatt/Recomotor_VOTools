# Refactor Estructural — Pla d'Execució

**Objectiu**: reorganitzar en paquets sense cap canvi funcional.  
**Restriccions**: zero escriptura real a cap plataforma, 41 tests sempre en verd, cap import de RecomotorTools.

---

## Estructura final

```
OpistoVO_Facturas/
├── src/
│   ├── __init__.py
│   ├── lib/
│   │   ├── __init__.py
│   │   ├── credencials.py       ← _leer_json, paths APPDATA (extret de cada client)
│   │   └── marketplace.py       ← Protocol MarketplaceClient + PedidoInfo
│   ├── crm/
│   │   ├── __init__.py
│   │   └── vo_client.py         ← vo_client.py actual (mogut, no modificat)
│   ├── marketplaces/
│   │   ├── __init__.py
│   │   ├── opisto/
│   │   │   ├── __init__.py
│   │   │   └── client.py        ← opisto_client.py actual (mogut, no modificat)
│   │   └── ecooparts/
│   │       ├── __init__.py
│   │       └── client.py        ← ecooparts_client.py actual (mogut, no modificat)
│   └── flujos/
│       ├── __init__.py
│       ├── subir_factura.py     ← cmd_subir_factura extret de subir_facturas.py
│       └── marcar_enviado.py    ← cmd_marcar_enviado_{opisto,ecooparts} + run() genèric
├── cli.py                       ← NOU: argparse + cmd_* (crida src/flujos/*)
├── menu.py                      ← actualitzat: imports apunten a cli.py
├── subir_facturas.py            ← SHIM: re-exporta cli.main (una línia)
├── tests/
│   ├── __init__.py
│   └── test_ecooparts_client.py ← import actualitzat a src.marketplaces.ecooparts.client
└── scripts/  (sense canvis)
```

---

## Protocol i tipus

### `src/lib/marketplace.py`

```python
from typing import Protocol, runtime_checkable
from dataclasses import dataclass

@dataclass
class PedidoInfo:
    codigo: str          # EP14320423505 o ID Opisto
    idpedido: str        # id intern de la plataforma
    idestado: int        # estat actual (significat depenent de plataforma)
    # camps addicionals per plataforma via herència o **extra

@runtime_checkable
class MarketplaceClient(Protocol):
    def buscar_pedido(self, codigo_pedido: str) -> "PedidoInfo": ...
    def marcar_enviado(self, pedido: "PedidoInfo", envio: dict, *, dry_run: bool) -> None: ...
```

### `src/flujos/marcar_enviado.py` — `run()` genèric

```python
def run(codigo_pedido, *, plataforma, sesion_vo, cli_vo, sesion_plat, cli_plat, dry_run):
    """
    1. GET /ventas → extraer_datos_seguimiento_de_venta (fallback /envios)
    2. buscar_pedido(codigo_pedido) → PedidoInfo
    3. comprovar estat enviable (delegat al client)
    4. si dry_run: imprimir i sortir
    5. confirmar "SI"
    6. marcar_enviado(pedido, envio, dry_run=False)
    """
```

Cada client implementa la lògica d'estat pròpia (`enviable`, `ja_enviat`, missatge d'error).

---

## Fases

### Fase A — Crear esquelet de paquets (sense moure codi)

1. Crear `src/__init__.py` i tots els `__init__.py` intermedis buits.
2. Crear `src/lib/marketplace.py` amb `PedidoInfo` i `MarketplaceClient`.
3. Crear `src/lib/credencials.py` amb `_leer_json` i les constants de path APPDATA (copiat de qualsevol dels clients — no esborrar dels originals encara).
4. **Tests**: han de seguir passant (res canvia als clients reals).

### Fase B — Moure els clients (canvi d'ubicació, zero canvi de codi)

1. `ecooparts_client.py` → `src/marketplaces/ecooparts/client.py`  
   `src/marketplaces/ecooparts/__init__.py`: `from .client import *` (re-exporta tot el públic actual)
2. `opisto_client.py` → `src/marketplaces/opisto/client.py`  
   `src/marketplaces/opisto/__init__.py`: `from .client import *`
3. `vo_client.py` → `src/crm/vo_client.py`  
   `src/crm/__init__.py`: `from .vo_client import *`
4. Afegir alias de compatibilitat a l'arrel:
   ```python
   # ecooparts_client.py (shim)
   from src.marketplaces.ecooparts.client import *  # noqa: F401,F403
   ```
   Ídem per `opisto_client.py` i `vo_client.py`.
5. Actualitzar import a `tests/test_ecooparts_client.py`:  
   `import src.marketplaces.ecooparts.client as ec`
6. **Tests**: 41 en verd.

### Fase C — Extreure flujos

1. Crear `src/flujos/subir_factura.py`:  
   Moure `cmd_subir_factura` de `subir_facturas.py` sense canviar la lògica.
2. Crear `src/flujos/marcar_enviado.py`:  
   Moure `cmd_marcar_enviado_opisto` i `cmd_marcar_enviado_ecooparts`.  
   Afegir `run()` genèric que crida l'un o l'altre per `plataforma`.
3. **Tests**: 41 en verd (flujos no estan testats directament, però els clients sí).

### Fase D — Crear `cli.py` i convertir `subir_facturas.py` en shim

1. Crear `cli.py` amb argparse (còpia exacta de `subir_facturas.py`) però que crida `src/flujos/*`.
2. `subir_facturas.py` → shim:
   ```python
   # subir_facturas.py — shim de compatibilitat per als .bat existents
   from cli import main
   if __name__ == "__main__":
       main()
   ```
3. Actualitzar `menu.py`: els `cmd_*` ara vénen de `cli` o de `src/flujos/*`.
4. **Tests**: 41 en verd. Smoke manual: `python subir_facturas.py --help` ha de funcionar.

### Fase E — Smoke tests finals i neteja

1. `python subir_facturas.py marcar-enviado ecooparts EP14112430126 --dry-run` → sortida correcta.
2. `python cli.py marcar-enviado ecooparts EP14112430126 --dry-run` → ídem.
3. `python subir_facturas.py marcar-enviado opisto <pedido_opisto> --dry-run` → ídem.
4. Menú: totes les opcions accessibles sense error d'import.
5. Eliminar els shims d'arrel (`ecooparts_client.py`, `opisto_client.py`, `vo_client.py`) si cap `.bat` ni script extern els importa directament. Si hi ha dubte, mantenir els shims.
6. Actualitzar `context.md`: nova estructura, contract MarketplaceClient, checklist per afegir plataforma nova.

---

## Checklist per afegir una plataforma nova (post-refactor)

1. Crear `src/marketplaces/<nom>/client.py` que implementi `MarketplaceClient`.
2. Definir `CODI_RE` (regex de validació), `ESTAT_ENVIABLE`, `ESTAT_JA_ENVIAT`.
3. Afegir credencials a `src/lib/credencials.py` i script `.ps1` a `scripts/`.
4. Afegir cas a `src/flujos/marcar_enviado.run()` (o registrar al diccionari de clients).
5. Afegir opció al menú a `menu.py`.
6. Escriure tests unitaris a `tests/test_<nom>_client.py`.

---

## Restriccions que s'apliquen durant l'execució

- Cap escriptura real a cap plataforma (usar `--dry-run` per a qualsevol smoke test).
- Cap import de RecomotorTools.
- No canviar noms de fitxers de credencials ni de caché (`cred.json`, `cred_opisto.json`, etc.).
- Cada fase acaba amb `pytest tests/` en verd abans de passar a la següent.
- `subir_facturas.py` i `menu.py` han de seguir funcionant des dels `.bat` actuals sense cap canvi als `.bat`.
