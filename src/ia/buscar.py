"""Busca, entre los ejemplos guardados (los de este PC y los bajados de los demás),
las respuestas del equipo a casos parecidos al que hay que contestar.

TF-IDF sobre las palabras de los mensajes del cliente (sin acentos ni mayúsculas, sin
palabras vacías), con un empujón a los de la misma plataforma. En Python puro: con
unos miles de ejemplos va sobrado y no añade dependencias al .exe.
"""

from __future__ import annotations

import math
import re
import unicodedata
from collections import Counter
from typing import Any

from src.ia import almacen as alm_mod

_PALABRA = re.compile(r"[a-z0-9]{3,}")
_VACIAS = set("""
que los las del por con una para como pero mas sus este esta estos estas eso esto ese esa
hay muy ya solo tiene tienen tengo tienes ser son era fue sin sobre entre cuando donde
hola buenas buenos dias tardes gracias favor vale ok bien seria podria puede puedo
the and for you your with this that have from are les des une est pour pas qui dans vous
avec sur mais ont nous votre der die das und ist nicht mit sie ich che per non con sono
""".split())
BONUS_PLATAFORMA = 0.15


def _sin_acentos(texto: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", texto.casefold())
                   if unicodedata.category(c) != "Mn")


def palabras(texto: str) -> list[str]:
    return [p for p in _PALABRA.findall(_sin_acentos(texto or "")) if p not in _VACIAS]


def _texto_cliente(ejemplo: dict[str, Any]) -> str:
    return " ".join(f.get("texto", "") for f in ejemplo.get("conversacion") or []
                    if f.get("rol") == "cliente")


def todos_los_ejemplos(alm: alm_mod.Almacen | None = None) -> list[dict[str, Any]]:
    alm = alm or alm_mod.almacen()
    unicos: dict[str, dict] = {}
    for e in alm.leer(alm_mod.EJEMPLOS) + alm.leer_remotos(alm_mod.EJEMPLOS):
        if e.get("id") and e.get("respuesta", {}).get("texto"):
            unicos.setdefault(e["id"], e)
    return list(unicos.values())


def semblantes(consulta: str, ejemplos: list[dict[str, Any]], plataforma: str = "",
               n: int = 6, excluir: str = "") -> list[dict[str, Any]]:
    """Los ``n`` ejemplos más parecidos a ``consulta`` (texto del cliente). ``excluir``:
    prefijo de id que no cuenta (la propia conversación)."""
    candidatos = [e for e in ejemplos if not (excluir and str(e.get("id", "")).startswith(excluir))]
    docs = [Counter(palabras(_texto_cliente(e))) for e in candidatos]
    q = Counter(palabras(consulta))
    if not q or not candidatos:
        return []
    total = len(docs)
    df = Counter(p for d in docs for p in d)
    idf = {p: math.log((1 + total) / (1 + df[p])) + 1 for p in set(df) | set(q)}

    def vector(c: Counter) -> dict[str, float]:
        return {p: (1 + math.log(f)) * idf[p] for p, f in c.items()}

    vq = vector(q)
    nq = math.sqrt(sum(v * v for v in vq.values()))
    puntuados = []
    for e, d in zip(candidatos, docs):
        if not d:
            continue
        vd = vector(d)
        nd = math.sqrt(sum(v * v for v in vd.values()))
        coseno = sum(vq[p] * vd[p] for p in vq.keys() & vd.keys()) / (nq * nd)
        if coseno <= 0:
            continue
        if plataforma and e.get("plataforma") == plataforma:
            coseno += BONUS_PLATAFORMA
        puntuados.append((coseno, e.get("fecha", ""), e))
    puntuados.sort(key=lambda x: (x[0], x[1]), reverse=True)
    return [e for _s, _f, e in puntuados[:n]]
