"""Ejemplos «lo que dice el cliente → lo que le contestamos», para entrenar a un
agente (usuario 08/11/2026). Uno por cada respuesta nuestra a un cliente, con los
mensajes de antes como contexto. Formato propio y neutro (una línea JSON):

    {"version": 1, "id": "respondio:123:m9", "plataforma": "respondio",
     "idioma_cliente": "FR", "fecha": "2026-11-08T10:00:00+00:00",
     "origen": "votools" | "plataforma" | "agente_ia",
     "contexto": {"id_pieza": "1610101", "referencia": "Culasse 1.6 HDi"},
     "conversacion": [{"rol": "cliente" | "nosotros" | "agente_ia" | "automatico",
                       "texto": "…",
                       "texto_original": "…"}],
     "respuesta": {"texto": "…", "texto_enviado": "…"}}

``texto`` va siempre en castellano (la traducción de DeepL si el cliente escribe en
otro idioma; lo que escribimos nosotros antes de traducirlo). ``texto_original`` /
``texto_enviado`` solo salen si son distintos. Todo pasa por ``anonimizar`` antes.

Las respuestas de los agentes IA de respond.io también se guardan, marcadas con
``origen: "agente_ia"`` (usuario 08/11/2026): sirven para revisar cómo contestan,
pero el asistente de VOTools solo imita las de personas. Los comentarios internos,
las automatizaciones y difusiones (plantillas), los mensajes del bot («🤖: …»), los
vacíos (solo un adjunto) y las respuestas sin mensaje del cliente delante no son
ejemplos.
"""

from __future__ import annotations

from typing import Any

from recomotor_conectors.chats.modelo import ENTRANTE, SALIENTE, Conversacion, Mensaje
from recomotor_conectors.anonimizar import anonimizar

VERSION = 1
MAX_CONTEXTO = 6          # mensajes de antes de la respuesta que van como contexto


def _id_pieza(conv: Conversacion) -> str:
    """El ID del ERP que dan Opisto (GalaxyId) y FranceCasse (como en Chats)."""
    if conv.plataforma == "opisto":
        return str(conv.extra.get("galaxy_id") or "")
    if conv.plataforma == "francecasse":
        return str(conv.extra.get("id_pieza") or "")
    return ""


def _en_castellano(m: Mensaje) -> str:
    return (m.traduccion or m.texto or "").strip()


# Mensajes automáticos del bot de respond.io («🤖: Gracias por escribirnos…», menús):
# no los escribe nadie del equipo, así que ni son respuesta ni contexto útil.
_BOT = "🤖"


def _es_bot(m: Mensaje) -> bool:
    return m.texto.lstrip().startswith(_BOT) or (m.traduccion or "").lstrip().startswith(_BOT)


# Autores que pone el conector de respond.io a lo que no escribe una persona del equipo
# (``respondio._ORIGEN``): los agentes IA del propio respond.io, las automatizaciones
# y las difusiones.
AGENTE_IA = "Agente IA"
PLANTILLAS = ("Automatización", "Difusión")          # textos fijos: nunca son ejemplo
AUTORES_AUTOMATICOS = (AGENTE_IA, *PLANTILLAS)
ORIGEN_AGENTE_IA = "agente_ia"


def _rol(m: Mensaje) -> str:
    if m.direccion == ENTRANTE:
        return "cliente"
    if m.autor == AGENTE_IA:
        return ORIGEN_AGENTE_IA
    return "automatico" if m.autor in PLANTILLAS else "nosotros"


def es_automatico(m: Mensaje) -> bool:
    return m.autor in AUTORES_AUTOMATICOS


def construir(conv: Conversacion, mensajes: list[Mensaje],
              agentes: list[str] | None = None) -> list[dict[str, Any]]:
    clientes = [conv.cliente]
    if conv.plataforma == "respondio":
        clientes.append(conv.referencia)          # el teléfono va en la referencia
    nombres_agentes = sorted({*(agentes or []),
                              *(m.autor for m in mensajes
                                if m.direccion == SALIENTE and m.autor
                                and m.autor not in ("VOTools", conv.cliente, "API",
                                                    *AUTORES_AUTOMATICOS))})

    def limpio(texto: str) -> str:
        return anonimizar(texto, clientes, nombres_agentes)

    hablados = [m for m in mensajes if m.direccion in (ENTRANTE, SALIENTE) and not _es_bot(m)]
    referencia = "" if conv.plataforma == "respondio" else limpio(conv.referencia)
    contexto = {k: v for k, v in (("id_pieza", _id_pieza(conv)),
                                  ("referencia", referencia)) if v}
    idioma = next((m.idioma for m in reversed(hablados)
                   if m.direccion == ENTRANTE and m.idioma), "")
    salida: list[dict[str, Any]] = []
    for i, m in enumerate(hablados):
        respuesta = _en_castellano(m)
        if (m.direccion != SALIENTE or not respuesta or m.id_externo.startswith("local-")
                or m.autor in PLANTILLAS):
            continue                   # «local-»: provisional hasta releer el hilo
        antes = [x for x in hablados[max(0, i - MAX_CONTEXTO):i] if _en_castellano(x)]
        if not antes or antes[-1].direccion != ENTRANTE:
            continue                   # sin pregunta del cliente justo antes
        conversacion = []
        for x in antes:
            fila = {"rol": _rol(x), "texto": limpio(_en_castellano(x))}
            if x.traduccion and x.texto.strip() and x.texto.strip() != x.traduccion.strip():
                fila["texto_original"] = limpio(x.texto)
            conversacion.append(fila)
        resp = {"texto": limpio(respuesta)}
        if m.traduccion and m.texto.strip() and m.texto.strip() != m.traduccion.strip():
            resp["texto_enviado"] = limpio(m.texto)
        salida.append({
            "version": VERSION,
            "id": f"{conv.clave}:{m.id_externo}",
            "plataforma": conv.plataforma,
            "idioma_cliente": idioma or "ES",
            "fecha": m.fecha.isoformat(),
            "origen": (ORIGEN_AGENTE_IA if m.autor == AGENTE_IA
                       else "votools" if m.autor in ("VOTools", "API") else "plataforma"),
            "contexto": contexto,
            "conversacion": conversacion,
            "respuesta": resp,
        })
    return salida


# --- Exportar a cada proveedor ---------------------------------------------------

def a_claude(ejemplo: dict[str, Any]) -> list[dict[str, str]]:
    """Turnos de la API de mensajes de Claude (``user``/``assistant``), para ponerlos
    como ejemplos en el prompt. Los turnos seguidos del mismo rol se juntan."""
    turnos: list[dict[str, str]] = []
    for fila in ejemplo["conversacion"]:
        rol = "user" if fila["rol"] == "cliente" else "assistant"
        if turnos and turnos[-1]["role"] == rol:
            turnos[-1]["content"] += "\n" + fila["texto"]
        else:
            turnos.append({"role": rol, "content": fila["texto"]})
    if turnos and turnos[0]["role"] == "assistant":
        turnos.pop(0)                  # la API empieza siempre por «user»
    turnos.append({"role": "assistant", "content": ejemplo["respuesta"]["texto"]})
    return turnos


def a_chat_estandar(ejemplo: dict[str, Any], sistema: str = "") -> dict[str, Any]:
    """Formato de chat «messages» (system/user/assistant) que usan la mayoría de
    proveedores con API compatible con OpenAI, entre ellos Grok."""
    mensajes = [{"role": "system", "content": sistema}] if sistema else []
    return {"messages": mensajes + a_claude(ejemplo)}
