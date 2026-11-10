"""Precio que puede dar el asistente según el cliente (usuario 08/11/2026).

Base: ``precio_venta`` del ERP (sin IVA; ``pvp`` = ``precio_venta`` × 1,21).

- Particular (WhatsApp con «NombreEmpresa» = «Particular»): +20 %, con IVA incluido.
- Profesional (WhatsApp con nombre de empresa) y clientes de RecambioFácil: +5 %,
  «+ IVA» (sin IVA).
- WhatsApp sin «NombreEmpresa»: no se sabe; el asistente no da precio y pregunta si
  es profesional o particular.
- Resto de plataformas (Opisto, eBay, Ecooparts, Ovoko, FranceCasse): el cliente ve
  el precio en el anuncio; el asistente no da ninguno.
"""

from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from recomotor_conectors.chats.modelo import Conversacion

MARGEN_PARTICULAR = Decimal("0.20")
MARGEN_PROFESIONAL = Decimal("0.05")
IVA = Decimal("0.21")
PARTICULAR, PROFESIONAL, DESCONOCIDO = "particular", "profesional", "desconocido"


def tipo_cliente(conv: Conversacion) -> str | None:
    """None = en esta plataforma el asistente no da precio."""
    if conv.plataforma == "recambiofacil":
        return PROFESIONAL
    if conv.plataforma != "respondio":
        return None
    empresa = str(conv.extra.get("empresa") or "").strip()
    if not empresa:
        return DESCONOCIDO
    return PARTICULAR if "particular" in empresa.casefold() else PROFESIONAL


def _euros(valor: Decimal) -> str:
    texto = f"{valor.quantize(Decimal('0.01'), ROUND_HALF_UP):,.2f}"
    return texto.replace(",", " ").replace(".", ",").replace(" ", ".")


def precio_para(precio_venta: str | float | None, tipo: str | None) -> str | None:
    """Texto del precio para ese tipo de cliente, o None si no se puede dar."""
    if tipo not in (PARTICULAR, PROFESIONAL):
        return None
    try:
        base = Decimal(str(precio_venta).replace(",", "."))
    except (InvalidOperation, ValueError):
        return None
    if base <= 0:
        return None
    if tipo == PROFESIONAL:
        return f"{_euros(base * (1 + MARGEN_PROFESIONAL))} € + IVA"
    return f"{_euros(base * (1 + MARGEN_PARTICULAR) * (1 + IVA))} € IVA incluido"
