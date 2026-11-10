"""Datos para el agente de IA: anonimizar, ejemplos, almacén local, subida a Drive y
registro de uso (usuario 08/11/2026)."""

import json
from datetime import datetime, timedelta, timezone

import httpx

from recomotor_conectors.chats.modelo import COMENTARIO, ENTRANTE, SALIENTE, Conversacion, Mensaje
from src.ia import almacen, drive_datos, ejemplos
from recomotor_conectors.anonimizar import anonimizar

T0 = datetime(2026, 11, 8, 9, 0, tzinfo=timezone.utc)


def _m(i, direccion, texto, minutos, **kw):
    return Mensaje(f"m{i}", direccion, texto, T0 + timedelta(minutes=minutos), **kw)


# --- Anonimizar -----------------------------------------------------------------

def test_anonimizar_tapa_datos_personales_y_deja_referencias():
    t = anonimizar("Soy Pierre Martin, +33 6 12 34 56 78, pierre.m@gmail.com. "
                   "Enviar a Calle Mayor 23, 2º 1ª, 08001 Barcelona. DNI 12345678Z. "
                   "IBAN ES91 2100 0418 4502 0005 1332. Ref 03L198119, 120,50 €, pieza 1610101",
                   clientes=["Pierre Martin"])
    for dato in ("Pierre", "Martin", "+33", "gmail", "Mayor", "08001", "12345678Z", "ES91"):
        assert dato not in t
    for marca in ("[CLIENTE]", "[TELEFONO]", "[CORREO]", "[DIRECCION]", "[DOCUMENTO]", "[IBAN]"):
        assert marca in t
    assert "03L198119" in t and "120,50 €" in t and "1610101" in t


def test_anonimizar_moviles_espanoles_nombres_sin_acento_y_otras_direcciones():
    assert anonimizar("llámame al 612 345 678 o 612345678") == \
        "llámame al [TELEFONO] o [TELEFONO]"
    assert anonimizar("Gracias JOSE, soy Marc", ["José López"], ["Marc Cuñat"]) == \
        "Gracias [CLIENTE], soy [AGENTE]"
    assert anonimizar("Livraison: 12 rue de la Paix, 75002 Paris") == \
        "Livraison: [DIRECCION] Paris"
    assert "[ENLACE]" in anonimizar("mira https://wa.me/34600000000")
    assert anonimizar("motor 1.6 HDi de 2015 con 120000 km") == \
        "motor 1.6 HDi de 2015 con 120000 km"


# --- Ejemplos ---------------------------------------------------------------------

def _conv(**kw):
    datos = dict(plataforma="opisto", id_externo="77", cliente="Pierre Martin",
                 referencia="ID 1610101 · Culasse", extra={"galaxy_id": "1610101"})
    datos.update(kw)
    return Conversacion(**datos)


def test_un_ejemplo_por_respuesta_con_contexto_traducido_y_anonimizado():
    mensajes = [
        _m(1, ENTRANTE, "Bonjour, la culasse est disponible ?", 0,
           traduccion="Hola, ¿la culata está disponible?", idioma="FR"),
        _m(2, COMENTARIO, "ojo, revisar stock", 1),
        _m(3, SALIENTE, "Oui, elle est en stock.", 2, autor="VOTools",
           traduccion="Sí, está en stock."),
        _m(4, ENTRANTE, "Merci ! Mon numéro: +33 6 12 34 56 78", 3,
           traduccion="¡Gracias! Mi número: +33 6 12 34 56 78", idioma="FR"),
        _m(5, SALIENTE, "", 4),                                   # solo un adjunto
        _m(6, SALIENTE, "De nada Pierre", 5, autor="Ana Puig"),
    ]
    salida = ejemplos.construir(_conv(), mensajes)
    assert [e["id"] for e in salida] == ["opisto:77:m3", "opisto:77:m6"]
    primero, segundo = salida
    assert primero["idioma_cliente"] == "FR" and primero["origen"] == "votools"
    assert primero["contexto"] == {"id_pieza": "1610101", "referencia": "ID 1610101 · Culasse"}
    assert primero["conversacion"] == [{"rol": "cliente",
                                        "texto": "Hola, ¿la culata está disponible?",
                                        "texto_original": "Bonjour, la culasse est disponible ?"}]
    assert primero["respuesta"] == {"texto": "Sí, está en stock.",
                                    "texto_enviado": "Oui, elle est en stock."}
    assert segundo["origen"] == "plataforma"
    assert segundo["respuesta"]["texto"] == "De nada [CLIENTE]"
    assert "[TELEFONO]" in segundo["conversacion"][-1]["texto"]
    assert "ojo" not in json.dumps(salida, ensure_ascii=False)       # comentario interno fuera


def test_sin_pregunta_del_cliente_delante_no_hay_ejemplo_y_whatsapp_sin_telefono():
    conv = _conv(plataforma="respondio", cliente="Ana", referencia="+34 600 000 000", extra={})
    mensajes = [_m(1, SALIENTE, "Buenos días, le escribimos por su pedido", 0),
                _m(2, ENTRANTE, "Hola, soy Ana, llamadme al +34 600 000 000", 1),
                _m(3, SALIENTE, "Le llamamos ahora", 2, autor="VOTools")]
    mensajes[2].id_externo = "local-123"                    # provisional: no cuenta
    assert ejemplos.construir(conv, mensajes) == []
    mensajes[2].id_externo = "m3"
    (e,) = ejemplos.construir(conv, mensajes)
    assert "referencia" not in e["contexto"]
    assert e["conversacion"][-1]["texto"] == "Hola, soy [CLIENTE], llamadme al [TELEFONO]"


def test_exportar_a_claude_y_a_chat_estandar():
    e = {"conversacion": [{"rol": "nosotros", "texto": "Le escribimos"},
                          {"rol": "cliente", "texto": "Hola"},
                          {"rol": "cliente", "texto": "¿Precio?"}],
         "respuesta": {"texto": "120 €"}}
    assert ejemplos.a_claude(e) == [{"role": "user", "content": "Hola\n¿Precio?"},
                                    {"role": "assistant", "content": "120 €"}]
    assert ejemplos.a_chat_estandar(e, "Eres de Recomotor")["messages"][0] == \
        {"role": "system", "content": "Eres de Recomotor"}


# --- Almacén local ----------------------------------------------------------------

def test_almacen_un_fichero_por_dia_y_pc_sin_repetir_ejemplos(tmp_path):
    a = almacen.Almacen(tmp_path, pc="PC1")
    assert a.anadir(almacen.EJEMPLOS, [{"id": "x:1"}, {"id": "x:2"}, {"id": "x:1"}], T0) == 2
    assert a.anadir(almacen.EJEMPLOS, [{"id": "x:2"}, {"id": "x:3"}], T0) == 1
    otro = almacen.Almacen(tmp_path, pc="PC1")             # al reabrir la app, igual
    assert otro.anadir(almacen.EJEMPLOS, [{"id": "x:3"}], T0) == 0
    (fichero,) = a.ficheros(almacen.EJEMPLOS)
    assert fichero.name.endswith("_PC1.jsonl") and fichero.name.startswith("2026-11-08")
    assert [r["id"] for r in a.leer(almacen.EJEMPLOS)] == ["x:1", "x:2", "x:3"]
    a.anadir(almacen.USO, [{"evento": "a"}, {"evento": "a"}], T0)     # el uso sí se repite
    assert len(a.leer(almacen.USO)) == 2


def test_recopilar_desde_chats_va_al_almacen_de_la_app(datos_ia_activos):
    from vo_tools.chats import service
    mensajes = [_m(1, ENTRANTE, "¿Precio?", 0), _m(2, SALIENTE, "120 €", 1, autor="VOTools")]
    assert service.recopilar_ejemplos(_conv(), mensajes) == 1
    assert service.recopilar_ejemplos(_conv(), mensajes) == 0            # ya guardado
    assert almacen.almacen().leer(almacen.EJEMPLOS)[0]["respuesta"]["texto"] == "120 €"


# --- Subida a Drive ---------------------------------------------------------------

class _DriveFalso:
    def __init__(self):
        self.peticiones, self.ficheros, self.carpetas, self.padres, self._n = [], {}, {}, {}, 0

    def __call__(self, req: httpx.Request) -> httpx.Response:
        self.peticiones.append((req.method, req.url.path))
        assert req.headers["Authorization"] == "Bearer tok"
        if req.method == "GET":
            q = req.url.params["q"]
            nombre = q.split("name='")[1].split("'")[0]
            padre = q.split(" in parents")[0].rsplit("'", 2)[1] if " in parents" in q else None
            clave = (nombre, padre)
            return httpx.Response(200, json={"files": [{"id": self.carpetas[clave]}]
                                             if clave in self.carpetas else []})
        self._n += 1
        fid = f"f{self._n}"
        if req.method == "POST" and "upload" not in req.url.path:
            meta = json.loads(req.content)
            self.carpetas[(meta["name"], (meta.get("parents") or [None])[0])] = fid
        elif req.method == "POST":
            cuerpo = req.content.split(b'\r\n\r\n', 1)[1]
            meta = json.loads(cuerpo.split(b'\r\n', 1)[0])
            self.padres[fid] = meta["parents"][0]
            self.ficheros[fid] = req.content
        else:
            fid = req.url.path.rsplit("/", 1)[1]
            self.ficheros[fid] = req.content
        return httpx.Response(200, json={"id": fid})


def test_sincronizar_crea_carpetas_sube_nuevos_y_solo_lo_que_crece(tmp_path):
    a = almacen.Almacen(tmp_path, pc="PC1")
    a.anadir(almacen.EJEMPLOS, [{"id": "x:1"}], T0)
    a.anadir(almacen.USO, [{"evento": "inicio"}], T0)
    falso = _DriveFalso()
    with httpx.Client(transport=httpx.MockTransport(falso)) as cli:
        assert drive_datos.sincronizar(cli, lambda _c: "tok", a) == 2
        nombres = {n: p for (n, p) in falso.carpetas}
        assert sorted(n for n, _p in falso.carpetas) ==             ["2026-11", "2026-11", "VOTools_Memory", "ejemplos", "uso"]
        raiz = falso.carpetas[("VOTools_Memory", None)]
        assert nombres["ejemplos"] == raiz and nombres["uso"] == raiz
        meses = {falso.carpetas[(n, p)] for n, p in falso.carpetas if n == "2026-11"}
        assert set(falso.padres.values()) == meses              # cada fichero en su mes
        assert {p for n, p in falso.carpetas if n == "2026-11"} ==             {falso.carpetas[("ejemplos", raiz)], falso.carpetas[("uso", raiz)]}
        falso.peticiones.clear()
        assert drive_datos.sincronizar(cli, lambda _c: "tok", a) == 0      # nada nuevo
        assert falso.peticiones == []
        a.anadir(almacen.USO, [{"evento": "boton"}], T0)
        assert drive_datos.sincronizar(cli, lambda _c: "tok", a) == 1
        assert [m for m, _p in falso.peticiones] == ["PATCH"]             # se actualiza
    assert b"boton" in list(falso.ficheros.values())[-1]


def test_sincronizar_borra_en_local_lo_viejo_ya_subido(tmp_path):
    a = almacen.Almacen(tmp_path, pc="PC1")
    viejo = datetime.now(timezone.utc) - timedelta(days=almacen.DIAS_LOCAL + 5)
    a.anadir(almacen.USO, [{"evento": "viejo"}], viejo)
    a.anadir(almacen.USO, [{"evento": "hoy"}])
    with httpx.Client(transport=httpx.MockTransport(_DriveFalso())) as cli:
        drive_datos.sincronizar(cli, lambda _c: "tok", a)
    assert [r["evento"] for r in a.leer(almacen.USO)] == ["hoy"]


# --- Registro de uso --------------------------------------------------------------

def test_registro_de_uso_botones_tareas_y_modulo(qapp, esperar_hilos, datos_ia_activos):
    from vo_tools import uso
    from vo_tools.ui.components import Button
    from vo_tools.workers import run_in_thread

    uso.poner_modulo("chats")
    Button("Enviar").click()

    def consultar_pendientes():
        return 1

    def falla():
        raise ValueError("x")

    run_in_thread(consultar_pendientes)
    run_in_thread(falla, on_error=lambda e: None)
    esperar_hilos()
    eventos = almacen.almacen().leer(almacen.USO)
    boton = next(e for e in eventos if e["evento"] == "boton")
    assert boton["detalle"] == "Enviar" and boton["modulo"] == "chats"
    assert boton["pc"] == "PRUEBAS" and boton["version"]
    tareas = {e["detalle"]: e["resultado"] for e in eventos if e["evento"] == "tarea"}
    # Otras pruebas pueden dejar tareas en marcha que acaban aquí: solo cuentan las nuestras.
    assert tareas["consultar_pendientes"] == "ok" and tareas["falla"] == "ValueError"


def test_desactivado_no_registra_ni_recopila(monkeypatch):
    from vo_tools import uso
    from vo_tools.chats import service
    monkeypatch.setenv("VOTOOLS_SIN_DATOS_IA", "1")
    uso.registrar("boton", "Enviar")
    mensajes = [_m(1, ENTRANTE, "¿Precio?", 0), _m(2, SALIENTE, "120 €", 1)]
    assert service.recopilar_ejemplos(_conv(), mensajes) == 0
    assert almacen.almacen().leer(almacen.USO) == [] == almacen.almacen().leer(almacen.EJEMPLOS)
    assert drive_datos.sincronizar_ahora() == 0


def test_los_mensajes_del_bot_de_respondio_no_son_ejemplo_ni_contexto():
    conv = _conv(plataforma="respondio", cliente="Ana", referencia="+34 600 000 000", extra={})
    mensajes = [_m(1, ENTRANTE, "Hola", 0),
                _m(2, SALIENTE, "🤖: Gracias por escribirnos. Elige una opción: [🔴 Otros]", 1),
                _m(3, ENTRANTE, "Busco un motor", 2),
                _m(4, SALIENTE, "¿Me indicas la referencia?", 3, autor="Marc")]
    (e,) = ejemplos.construir(conv, mensajes)
    assert e["id"] == "respondio:+34 600 000 000:m4" or e["id"].endswith(":m4")
    assert [f["texto"] for f in e["conversacion"]] == ["Hola", "Busco un motor"]
