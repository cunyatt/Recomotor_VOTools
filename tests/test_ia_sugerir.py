"""Asistente de respuestas (fase 2): configuración central, búsqueda de parecidos,
borrador con Claude (cliente falso, sin red), Drive y botón de Chats."""

import json
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import httpx
import pytest

from recomotor_conectors.chats.modelo import ENTRANTE, Conversacion, Mensaje
from src.ia import agente_config, almacen, buscar, drive_datos, sugerir

T0 = datetime(2026, 11, 8, 9, 0, tzinfo=timezone.utc)


def _m(i, direccion, texto, minutos, **kw):
    return Mensaje(f"m{i}", direccion, texto, T0 + timedelta(minutes=minutos), **kw)


def _ej(i, plataforma, cliente, respuesta):
    return {"id": f"x:{i}", "plataforma": plataforma, "fecha": f"2026-11-0{i}",
            "conversacion": [{"rol": "cliente", "texto": cliente}],
            "respuesta": {"texto": respuesta}}


# --- Configuración central ----------------------------------------------------------

def test_config_clave_cifrada_admin_y_clave_vacia_conserva_la_anterior(tmp_path):
    a = almacen.Almacen(tmp_path, pc="PC1")
    assert not agente_config.disponible(a) and agente_config.leer(a).modelo == "claude-sonnet-5-5"
    cfg = agente_config.nueva("claude-opus-5-5", True, "sk-ant-secreta", "mcuñat")
    agente_config.guardar_local(cfg, "Sé breve.", a)
    crudo = (tmp_path / "agente" / "config.json").read_text(encoding="utf-8")
    assert "sk-ant-secreta" not in crudo and "clave_cifrada" in crudo
    leida = agente_config.leer(a)
    assert leida.clave == "sk-ant-secreta" and leida.modelo == "claude-opus-5-5"
    assert agente_config.disponible(a) and agente_config.instrucciones(a) == "Sé breve."
    otra = agente_config.nueva("modelo-raro", False, "", "mcuñat", leida)
    assert otra.clave == "sk-ant-secreta" and otra.modelo == "claude-sonnet-5-5"
    assert agente_config.es_admin("MCUNAT") and agente_config.es_admin(" mcuñat ")
    assert not agente_config.es_admin("ana")


def test_sin_instrucciones_en_drive_usa_las_de_partida(tmp_path):
    texto = agente_config.instrucciones(almacen.Almacen(tmp_path))
    assert "Tutea" in texto and "ALMACENADA" in texto


def test_ejemplos_del_prompt_solo_con_los_ultimos_mensajes():
    conv = Conversacion(plataforma="ebay", id_externo="1", cliente="X")
    ej = {"plataforma": "ebay", "respuesta": {"texto": "Respuesta"},
          "conversacion": [{"rol": "cliente", "texto": f"m{i}"} for i in range(6)]}
    _, usuario = sugerir.prompt("I", [ej], "", conv, ["Cliente: hola"], "ES")
    assert "m1" not in usuario and all(f"m{i}" in usuario for i in range(2, 6))


# --- Buscar parecidos ---------------------------------------------------------------

def test_semblantes_por_palabras_con_empujon_de_plataforma():
    ejemplos = [_ej(1, "ebay", "¿Tenéis el turbo del Golf disponible?", "Sí, lo tenemos."),
                _ej(2, "opisto", "¿Cuánto cuesta el envío a Francia?", "El envío son 40 €."),
                _ej(3, "respondio", "Hola, ¿el turbo está disponible?", "Lo compruebo."),
                _ej(4, "ebay", "Gracias", "De nada")]
    sel = buscar.semblantes("¿Está disponible el turbo?", ejemplos, "respondio", n=2)
    assert [e["id"] for e in sel] == ["x:3", "x:1"]
    assert buscar.semblantes("¿Está disponible el turbo?", ejemplos, "", n=5,
                             excluir="x:3")[0]["id"] == "x:1"
    assert buscar.semblantes("hola gracias", ejemplos) == []      # solo palabras vacías


def test_todos_los_ejemplos_junta_los_de_este_pc_y_los_bajados(tmp_path):
    a = almacen.Almacen(tmp_path, pc="PC1")
    a.anadir(almacen.EJEMPLOS, [_ej(1, "ebay", "hola turbo", "sí")])
    remotos = tmp_path / almacen.REMOTOS / "ejemplos"
    remotos.mkdir(parents=True)
    (remotos / "2026-11-08_PC2.jsonl").write_text(
        json.dumps(_ej(2, "ebay", "motor", "no")) + "\n" + json.dumps(_ej(1, "ebay", "x", "y")) + "\n",
        encoding="utf-8")
    assert sorted(e["id"] for e in buscar.todos_los_ejemplos(a)) == ["x:1", "x:2"]


# --- Borrador con Claude ------------------------------------------------------------

class _ClienteFalso:
    def __init__(self, datos=None, stop="end_turn", modelo="claude-sonnet-5-5"):
        self.llamadas = []
        datos = datos if datos is not None else {"respuesta": "Hola [CLIENTE], sí, la tenemos.",
                                                 "pasar_a_persona": False, "motivo": ""}

        def create(**kw):
            self.llamadas.append(kw)
            return SimpleNamespace(stop_reason=stop, model=modelo,
                                   content=[SimpleNamespace(type="text", text=json.dumps(datos))])

        self.beta = SimpleNamespace(messages=SimpleNamespace(create=create))


def _activar(a, modelo="claude-sonnet-5-5"):
    agente_config.guardar_local(agente_config.nueva(modelo, True, "sk-test", "mcuñat"),
                                "INSTRUCCIONES DE PRUEBA", a)


def _conv():
    return Conversacion("opisto", "77", "Pierre Martin", referencia="ID 1610101",
                        fecha_ultimo=T0, ultima_direccion=ENTRANTE, ultimo_texto="dispo ?",
                        extra={"galaxy_id": "1610101"})


MENSAJES = [_m(1, ENTRANTE, "Bonjour, je suis Pierre, la culasse 03L198119 est dispo ? +33 6 12 34 56 78",
               0, traduccion="Hola, soy Pierre, ¿la culata 03L198119 está disponible? +33 6 12 34 56 78",
               idioma="FR")]


def test_sugerir_anonimiza_pone_ejemplos_y_erp_y_devuelve_el_nombre(tmp_path):
    a = almacen.Almacen(tmp_path, pc="PC1")
    _activar(a)
    a.anadir(almacen.EJEMPLOS, [_ej(1, "opisto", "¿La culata está disponible?", "Sí, la tenemos 👍🏻")])
    erp_vistos = []

    def erp(conv, textos):
        erp_vistos.append(textos)
        return "Referencia 03L198119: 1 pieza(s) ALMACENADA(S) en el ERP (ID 1610101)."

    cliente = _ClienteFalso()
    sug = sugerir.sugerir(_conv(), MENSAJES, cliente=cliente, alm=a, erp=erp)
    assert sug.texto == "Hola Pierre, sí, la tenemos." and not sug.pasar_a_persona
    assert sug.ejemplos == 1 and sug.modelo == "claude-sonnet-5-5"
    (kw,) = cliente.llamadas
    assert kw["model"] == "claude-sonnet-5-5" and kw["fallbacks"] == "default"
    assert kw["betas"] == ["server-side-fallback-2026-07-01"]
    assert kw["output_config"]["format"]["type"] == "json_schema"
    assert kw["system"][0]["text"].startswith("INSTRUCCIONES DE PRUEBA")
    usuario = kw["messages"][0]["content"]
    assert "Sí, la tenemos 👍🏻" in usuario and "ALMACENADA" in usuario and "FR" in usuario
    assert "Pierre" not in usuario and "+33" not in usuario       # a la API, anonimizado
    assert "[CLIENTE]" in usuario and "[TELEFONO]" in usuario
    assert "03L198119" in erp_vistos[0][0]                        # el ERP ve la referencia


def test_sugerir_guarda_la_medida_y_registra_lo_enviado(tmp_path, datos_ia_activos):
    a = almacen.Almacen(tmp_path, pc="PC1")
    _activar(a)
    sug = sugerir.sugerir(_conv(), MENSAJES, cliente=_ClienteFalso(), alm=a, erp=lambda c, t: "")
    sugerir.registrar_envio(sug, _conv(), MENSAJES, "Hola Pierre, sí, la tenemos. Te paso fotos.", a)
    sugerida, enviada = a.leer(almacen.SUGERENCIAS)
    assert sugerida["evento"] == "sugerida" and sugerida["sugerencia"].startswith("Hola [CLIENTE]")
    assert enviada["evento"] == "enviada" and enviada["id"] == sugerida["id"]
    assert 0.5 < enviada["parecido"] < 1 and "Pierre" not in enviada["final"]


def test_sugerir_errores_claros(tmp_path):
    a = almacen.Almacen(tmp_path, pc="PC1")
    with pytest.raises(sugerir.SugerirError, match="no está activado"):
        sugerir.sugerir(_conv(), MENSAJES, cliente=_ClienteFalso(), alm=a, erp=lambda c, t: "")
    _activar(a)
    with pytest.raises(sugerir.SugerirError, match="no ha querido"):
        sugerir.sugerir(_conv(), MENSAJES, cliente=_ClienteFalso(stop="refusal"), alm=a,
                        erp=lambda c, t: "")
    sug = sugerir.sugerir(_conv(), MENSAJES, alm=a, erp=lambda c, t: "", cliente=_ClienteFalso(
        {"respuesta": "Lo reviso con el equipo.", "pasar_a_persona": True, "motivo": "reclamación"}))
    assert sug.pasar_a_persona and sug.motivo == "reclamación"


def test_referencias_oem_y_personalizar():
    assert sugerir.referencias_oem(["Busco 03L198119 o 1S7G-9430, también 0281002",
                                    "mi móvil 612345678, año 2015, precio 120,50 €, km 120000"]) == \
        ["03L198119", "1S7G-9430", "0281002"]
    sin_nombre = Conversacion("respondio", "1", "+34 600 000 000")
    assert sugerir.personalizar("Hola [CLIENTE], te lo miro.", sin_nombre) == "Hola, te lo miro."
    assert sugerir.personalizar("Gracias [CLIENTE]", Conversacion("ebay", "1", "ANA LOPEZ")) == \
        "Gracias Ana"


# --- Drive: configuración y ejemplos de los demás PCs ---------------------------------

class _Drive:
    """Drive falso con carpetas, ficheros, listados por carpeta y descargas."""

    def __init__(self):
        self.items, self._n = {}, 0

    def _nuevo(self, **datos):
        self._n += 1
        fid = f"id{self._n}"
        self.items[fid] = {"modifiedTime": f"t{self._n}", **datos}
        return fid

    def __call__(self, req: httpx.Request) -> httpx.Response:
        ruta = req.url.path
        if req.method == "GET" and req.url.params.get("alt") == "media":
            return httpx.Response(200, content=self.items[ruta.rsplit("/", 1)[1]]["contenido"])
        if req.method == "GET":
            q = req.url.params["q"]
            nombre = q.split("name='")[1].split("'")[0] if "name='" in q else None
            padre = q.split(" in parents")[0].rsplit("'", 2)[1] if " in parents" in q else None
            solo_carpetas = "folder" in q
            files = [{"id": i, "name": d["name"], "modifiedTime": d["modifiedTime"]}
                     for i, d in self.items.items()
                     if (nombre is None or d["name"] == nombre)
                     and (padre is None or d.get("padre") == padre)
                     and (not solo_carpetas or d.get("carpeta"))]
            return httpx.Response(200, json={"files": files})
        if req.method == "POST" and "upload" not in ruta:
            meta = json.loads(req.content)
            fid = self._nuevo(name=meta["name"], padre=(meta.get("parents") or [None])[0], carpeta=True)
            return httpx.Response(200, json={"id": fid})
        if req.method == "POST":
            partes = req.content.split(b"\r\n\r\n", 2)
            meta = json.loads(partes[1].split(b"\r\n", 1)[0])
            contenido = partes[2].rsplit(b"\r\n--", 1)[0]
            fid = self._nuevo(name=meta["name"], padre=meta["parents"][0], contenido=contenido)
            return httpx.Response(200, json={"id": fid, "modifiedTime": self.items[fid]["modifiedTime"]})
        fid = ruta.rsplit("/", 1)[1]
        self._n += 1
        self.items[fid].update(contenido=req.content, modifiedTime=f"t{self._n}")
        return httpx.Response(200, json={"id": fid, "modifiedTime": self.items[fid]["modifiedTime"]})


def test_admin_publica_y_otro_pc_lo_baja_con_los_ejemplos_ajenos(tmp_path):
    drive = _Drive()
    admin = almacen.Almacen(tmp_path / "admin", pc="PC1")
    otro = almacen.Almacen(tmp_path / "otro", pc="PC2")
    admin.anadir(almacen.EJEMPLOS, [_ej(1, "ebay", "turbo", "sí")], T0)
    otro.anadir(almacen.EJEMPLOS, [_ej(2, "ebay", "motor", "no")], T0)
    cfg = agente_config.nueva("claude-sonnet-5-5", True, "sk-ant-x", "mcuñat")
    with httpx.Client(transport=httpx.MockTransport(drive)) as cli:
        tok = lambda _c: "tok"  # noqa: E731
        drive_datos.publicar_agente(cli, tok, cfg, "Normas nuevas", admin)
        drive_datos.sincronizar(cli, tok, admin)
        drive_datos.sincronizar(cli, tok, otro)
        assert drive_datos.traer(cli, tok, otro) == 3          # config, instrucciones y PC1
        assert drive_datos.traer(cli, tok, otro) == 0          # ya al día
        cfg2 = agente_config.nueva("claude-opus-5-5", True, "", "mcuñat", cfg)
        drive_datos.publicar_agente(cli, tok, cfg2, "Normas nuevas", admin)
        assert drive_datos.traer(cli, tok, otro) == 2          # los dos ficheros de agente
    leida = agente_config.leer(otro)
    assert leida.modelo == "claude-opus-5-5" and leida.clave == "sk-ant-x"
    assert agente_config.instrucciones(otro) == "Normas nuevas"
    assert [e["id"] for e in otro.leer_remotos(almacen.EJEMPLOS)] == ["x:1"]   # el suyo no
    assert sum(1 for d in drive.items.values() if d["name"] == "agente") == 1


# --- Botón en Chats ------------------------------------------------------------------

def test_boton_sugerir_solo_con_asistente_activo_y_rellena_la_caja(qapp, tmp_path, monkeypatch):
    from recomotor_conectors.chats import cache as ch
    from vo_tools.chats import widget as w

    llamadas = []
    monkeypatch.setattr(w, "run_in_thread", lambda f, *a, **k: llamadas.append((f, a, k)))
    c = ch.CacheChats(tmp_path / ch.FICHERO)
    c.poner_conversaciones([_conv()])
    from PySide6.QtCore import QSettings
    ajustes = QSettings(str(tmp_path / "ajustes.ini"), QSettings.Format.IniFormat)
    p = w.ChatsWidget(cache=c, auto=False, ajustes=ajustes)   # sin tocar el registro de Windows
    p.tabla.selectRow(0)
    assert p.btn_sugerir.isHidden()                      # sin activar, no se ve
    _activar(almacen.almacen())
    p.mensajes = list(MENSAJES)
    p._botones()
    assert not p.btn_sugerir.isHidden() and p.btn_sugerir.isEnabled()
    llamadas.clear()
    p.sugerir_respuesta()
    (f, args, k), = llamadas
    assert f is w.ia_sugerir.sugerir and args[0].clave == "opisto:77"
    assert p.btn_sugerir.text() == "Pensando…"
    sug = sugerir.Sugerencia("opisto:77:1", "Hola Pierre", "Hola [CLIENTE]", True, "reclamación",
                             "claude-sonnet-5-5", 2)
    k["on_ok"](sug)
    assert p.respuesta.toPlainText() == "Hola Pierre" and "persona" in p.info.texto()
    p.close()


def _erp_falso(monkeypatch, precio_ficha="200", precio_alt="199"):
    import src.crm.vo_client as vc
    import src.marketplaces.erp.client as erp
    monkeypatch.setattr(vc, "SesionVO", lambda: object())
    monkeypatch.setattr(erp, "pieza_completa", lambda s, c, i: {
        "nombre": "CULATA", "estado_id": 4, "pvp": "242", "precio_venta": precio_ficha,
        "ubicacion_string": "P3-E2", "referencia": "03L198119",
        "vehiculo": {"marca_string": "VW", "modelo_string": "Golf", "km": 87000}})
    pieza = erp.PiezaErp(id=1, id_referencia_plataforma="1610102", estado_id=4,
                         referencia="03L198119", nombre="CULATA", precio_venta=precio_alt,
                         ubicacion="P1-E1")
    monkeypatch.setattr(erp, "alternativas_almacenadas", lambda s, c, r: [pieza])


def test_contexto_erp_en_marketplace_sin_precios_ni_ubicaciones(monkeypatch):
    """En Opisto el precio es el del anuncio (usuario 08/11/2026): ni precio ni ubicación."""
    _erp_falso(monkeypatch)
    texto = sugerir.contexto_erp(_conv(), ["¿Tenéis la 03L198119?"])
    assert "ALMACENADA" in texto and "1610102" in texto and "VW Golf" in texto
    assert "precio es el del anuncio" in texto
    for dato in ("€", "242", "200", "199", "P3-E2", "P1-E1"):
        assert dato not in texto


def test_precio_segun_cliente_whatsapp_y_recambiofacil(monkeypatch):
    from src.ia import precios
    _erp_falso(monkeypatch, precio_alt="100")
    wa = Conversacion("respondio", "1", "Ana", referencia="+34600000000")
    texto = sugerir.contexto_erp(wa, ["¿Precio de la 03L198119?"])
    assert "€" not in texto and "lo resuelve una persona" in texto      # sin NombreEmpresa
    wa.extra["empresa"] = "Particular"
    assert "precio para este cliente: 145,20 € IVA incluido" in         sugerir.contexto_erp(wa, ["03L198119"])                          # 100 × 1,20 × 1,21
    wa.extra["empresa"] = "Talleres Pepe SL"
    assert "precio para este cliente: 105,00 € + IVA" in sugerir.contexto_erp(wa, ["03L198119"])
    rf = Conversacion("recambiofacil", "2", "Taller")
    assert precios.tipo_cliente(rf) == precios.PROFESIONAL
    assert precios.precio_para("1234.5", precios.PARTICULAR) == "1.792,49 € IVA incluido"
    assert precios.precio_para("", precios.PROFESIONAL) is None
    assert precios.precio_para("10", precios.DESCONOCIDO) is None


def test_respondio_lee_nombre_empresa_del_contacto():
    from recomotor_conectors.chats import respondio
    c = {"custom_fields": [{"name": "cif", "value": "B1"},
                           {"name": "nombre_empresa", "value": " Particular "}]}
    assert respondio.campo_contacto(c, respondio.CAMPO_EMPRESA) == "Particular"
    assert respondio.campo_contacto({"custom_fields": [{"name": "nombre_empresa",
                                                        "value": None}]}, "nombre_empresa") == ""
    assert respondio.campo_contacto({}, "nombre_empresa") == ""


def test_agentes_ia_de_respondio_contexto_si_ejemplo_no():
    """Usuario 08/11/2026: los agentes IA de respond.io piden ficha y datos de la pieza.
    Sus mensajes no son «respuestas del equipo»; sus notas internas sí sirven de contexto."""
    from recomotor_conectors.chats.modelo import COMENTARIO, SALIENTE
    from src.ia import ejemplos
    conv = Conversacion("respondio", "9", "Marta López", referencia="+34 611 222 333",
                        extra={"empresa": "Particular"})
    mensajes = [_m(1, ENTRANTE, "Hola, busco un faro", 0),
                _m(2, SALIENTE, "¿Me indicas la matrícula?", 1, autor="Agente IA"),
                _m(3, ENTRANTE, "1234KLM", 2),
                _m(4, COMENTARIO, "IA · Recepción · Particular · Marta López · 08025 · Ficha OK · "
                   "Motivo RECAMBIOS", 3, autor="Agente IA"),
                _m(5, SALIENTE, "Buenos días Marta, lo miramos ahora", 4, autor="Pau Vidal")]
    agente, persona = ejemplos.construir(conv, mensajes)
    assert agente["id"].endswith(":m2") and agente["origen"] == "agente_ia"      # se guarda, marcado
    assert persona["id"].endswith(":m5") and persona["origen"] == "plataforma"
    assert persona["respuesta"]["texto"] == "Buenos días [CLIENTE], lo miramos ahora"
    assert [f["rol"] for f in persona["conversacion"]] == ["cliente", "agente_ia", "cliente"]
    lineas, _consulta, _orig = sugerir.conversacion(conv, mensajes)
    assert lineas[1] == "Agente IA de respond.io: ¿Me indicas la matrícula?"
    nota = next(l for l in lineas if l.startswith("Nota interna"))
    assert "Marta" not in nota and "08025" not in nota and "[CP]" in nota and "RECAMBIOS" in nota
    assert lineas[-1] == "Nosotros: Buenos días [CLIENTE], lo miramos ahora"


def test_el_asistente_no_imita_a_los_agentes_ia(tmp_path):
    a = almacen.Almacen(tmp_path, pc="PC1")
    _activar(a)
    agente = _ej(1, "opisto", "¿La culata está disponible?", "RESPUESTA DEL AGENTE IA")
    agente["origen"] = "agente_ia"
    a.anadir(almacen.EJEMPLOS, [agente, _ej(2, "opisto", "¿La culata está disponible?",
                                            "RESPUESTA DE PERSONA")])
    cliente = _ClienteFalso()
    sug = sugerir.sugerir(_conv(), MENSAJES, cliente=cliente, alm=a, erp=lambda c, t: "")
    usuario = cliente.llamadas[0]["messages"][0]["content"]
    assert sug.ejemplos == 1 and "RESPUESTA DE PERSONA" in usuario
    assert "RESPUESTA DEL AGENTE IA" not in usuario
