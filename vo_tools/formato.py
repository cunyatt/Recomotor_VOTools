"""Cómo se enseñan importes y fechas en las pantallas (formato español).

Las plataformas devuelven texto crudo («243.3700», «2026-11-03T15:38:25.033»);
aquí se convierte a «243,37 €» y «03/11/2026 15:38». Si el valor no se
entiende se enseña tal cual, nunca se rompe la fila.
"""

from __future__ import annotations

from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation


def importe(valor: object, moneda: str = "€") -> str:
    """243.37 / '243.3700' -> '243,37 €'; miles con punto: '1.234,50 €'."""
    if valor is None or str(valor).strip() == "":
        return ""
    try:
        numero = Decimal(str(valor).strip().replace(",", ".")).quantize(
            Decimal("0.01"), rounding=ROUND_HALF_UP)
    except InvalidOperation:
        return str(valor)
    texto = f"{numero:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    return f"{texto} {moneda}".rstrip()


def fecha(valor: object, *, con_hora: bool = True) -> str:
    """ISO ('2026-11-03T15:38:25.033', con o sin zona) -> '03/11/2026 15:38'."""
    texto = str(valor or "").strip()
    if not texto:
        return ""
    try:
        momento = datetime.fromisoformat(texto.replace("Z", "+00:00"))
    except ValueError:
        try:  # fracciones de segundo con menos de 3/6 cifras en Pythons antiguos
            momento = datetime.fromisoformat(texto.split(".")[0])
        except ValueError:
            return texto
    return momento.strftime("%d/%m/%Y %H:%M" if con_hora else "%d/%m/%Y")
