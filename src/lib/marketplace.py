"""Protocol MarketplaceClient i tipus compartits."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol, runtime_checkable


@dataclass
class PedidoInfo:
    codigo: str       # codi extern (EP14320423505, ID Opisto, etc.)
    idpedido: str     # id intern de la plataforma
    idestado: int     # estat actual (semàntica depenent de plataforma)
    extra: dict[str, Any] = field(default_factory=dict)


@runtime_checkable
class MarketplaceClient(Protocol):
    def buscar_pedido(self, codigo_pedido: str) -> PedidoInfo: ...
    def marcar_enviado(self, pedido: PedidoInfo, envio: dict, *, dry_run: bool) -> None: ...
    def marcar_rotura_stock(self, pedido: PedidoInfo, piezas: list[str], *, dry_run: bool) -> None: ...
    def marcar_sin_transporte(self, pedido: PedidoInfo, *, dry_run: bool) -> None: ...
