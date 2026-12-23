"""Resol challenges de Cloudflare a ecooparts.com amb QtWebEngine.

Una sola pàgina persistent fa TOTES les peticions via ``fetch`` des de dins
del document, de manera que l'empremta TLS, el User-Agent i la cookie
``cf_clearance`` són sempre del mateix client. Canviar d'enginy entre el
challenge i les dades invalida la cookie; per això no es fa servir curl_cffi
en aquest connector quan el solver està actiu.

Transport de respostes: el cos es queda en un buffer JavaScript i es llegeix
amb ``runJavaScript`` per trossos de 256 KB. No s'usa ``document.title``
perquè Blink coalesceix els canvis de títol i es perdien trossos en respostes
grans (data.php amb moltes files, HTML de ?pag=vpe, PDFs de factura).

Requereix PySide6.QtWebEngineWidgets i una QApplication en execució.
``setup()`` es crida des de ``vo_tools/app.py``.
"""

from __future__ import annotations

import base64 as _b64
import json
import sys
import threading
import time
from urllib.parse import urlencode, urlparse

from PySide6.QtCore import QCoreApplication, QEvent, QObject, QTimer

_CF_TIMEOUT_S = 25          # resoldre el challenge
_LOGIN_TIMEOUT_S = 15       # POST de login
_POLL_MS = 100
_READ_SLICE = 262144        # 256 KB per lectura de resposta
_WARM_PATH = "/backoffice/"  # on és la protecció, no l'arrel
_RETRY_BACKOFF_S = 0.8

# Headers que el navegador gestiona sol i no s'han de passar a fetch().
_FORBIDDEN = frozenset((
    "cookie", "host", "connection", "content-length",
    "origin", "referer", "user-agent", "accept-encoding",
))

_instance = None


class _SolverError(RuntimeError):
    """No s'ha pogut preparar la pàgina o resoldre el challenge."""


# --- Cross-thread dispatch --------------------------------------------------

_CALL_EVENT_TYPE = QEvent.Type(QEvent.registerEventType())


class _CallEvent(QEvent):
    def __init__(self, fn):
        super().__init__(_CALL_EVENT_TYPE)
        self.fn = fn


class _EventReceiver(QObject):
    def customEvent(self, event):
        if isinstance(event, _CallEvent):
            event.fn()


def _webengine_ok() -> bool:
    try:
        from PySide6.QtWebEngineWidgets import QWebEngineView  # noqa: F401
        return True
    except ImportError:
        return False


def _strip_qt_ua(ua: str) -> str:
    """Treu el token QtWebEngine/x.y del User-Agent.

    Cloudflare compara l'UA amb l'empremta; el token delator fa nosa.
    """
    return " ".join(t for t in ua.split() if not t.startswith("QtWebEngine"))


class _Solver:
    """Creat al fil principal; invocable des de qualsevol fil."""

    def __init__(self) -> None:
        self._serial = threading.Lock()
        self._profile = None
        self._receiver = _EventReceiver()
        self._page = None
        self._view = None
        self._page_ready = False
        self._page_cookies: dict[str, str] = {}
        self._on_cookie = None
        self._base_url: str | None = None

    # --- Perfil i pàgina ---------------------------------------------------

    def _ensure_profile(self):
        if self._profile is not None:
            return self._profile
        from PySide6.QtWebEngineCore import QWebEngineProfile

        from src.lib.credencials import appdata_dir

        ruta = appdata_dir() / "cf_solver"
        ruta.mkdir(parents=True, exist_ok=True)
        p = QWebEngineProfile("cf_solver")
        p.setPersistentStoragePath(str(ruta / "datos"))
        p.setCachePath(str(ruta / "cache"))
        p.setPersistentCookiesPolicy(
            QWebEngineProfile.PersistentCookiesPolicy.ForcePersistentCookies)
        p.setHttpUserAgent(_strip_qt_ua(p.httpUserAgent()))
        self._profile = p
        return p

    def _poll_wait(self, check, timeout_s: float) -> bool:
        """Espera fins que check() és cert o fins al timeout. Retorna si ho és."""
        from PySide6.QtCore import QEventLoop

        loop = QEventLoop()
        timer = QTimer()
        timer.setSingleShot(True)
        timer.timeout.connect(loop.quit)
        deadline = time.monotonic() + timeout_s
        try:
            while time.monotonic() < deadline:
                if check():
                    return True
                timer.start(_POLL_MS)
                loop.exec()
        finally:
            timer.stop()
        return check()

    def _js_sync(self, expr: str, timeout: float = 8.0):
        """Avalua JS i espera el resultat. Retorna None si no arriba."""
        box: list = [None]
        self._page.runJavaScript(expr, lambda v: box.__setitem__(0, v))
        self._poll_wait(lambda: box[0] is not None, timeout)
        return box[0]

    def _ensure_page(self) -> None:
        """Crea la pàgina persistent amb el challenge resolt. Idempotent."""
        if self._page is not None and self._page_ready:
            return
        if self._base_url is None:
            raise _SolverError("base_url no fixada")

        self._destroy_page()

        from PySide6.QtCore import QUrl
        from PySide6.QtWebEngineCore import QWebEnginePage
        from PySide6.QtWebEngineWidgets import QWebEngineView

        profile = self._ensure_profile()
        load_count = [0]
        solved = [False]

        def on_cookie(cookie) -> None:
            name = bytes(cookie.name()).decode("utf-8", errors="replace")
            value = bytes(cookie.value()).decode("utf-8", errors="replace")
            self._page_cookies[name] = value
            if name == "cf_clearance":
                solved[0] = True

        def on_load(_ok) -> None:
            load_count[0] += 1

        self._on_cookie = on_cookie
        store = profile.cookieStore()
        store.cookieAdded.connect(on_cookie)

        page = QWebEnginePage(profile)
        page.loadFinished.connect(on_load)
        view = QWebEngineView()
        view.setPage(page)
        view.resize(640, 480)
        view.move(-10000, -10000)
        view.show()

        warm = self._base_url.rstrip("/") + _WARM_PATH
        print(f"[cf_solver] warmup {warm} …", file=sys.stderr)
        page.load(QUrl(warm))
        start = time.monotonic()

        def _loaded() -> bool:
            if solved[0]:
                return True
            # Sense challenge, n'hi ha prou que la pàgina hagi carregat.
            return load_count[0] > 0 and (time.monotonic() - start) > 4

        got = self._poll_wait(_loaded, _CF_TIMEOUT_S)
        page.loadFinished.disconnect(on_load)

        if not got:
            print("[cf_solver] warmup TIMEOUT", file=sys.stderr)
            self._destroy_page()
            raise _SolverError("Cloudflare no s'ha resolt (timeout)")

        if solved[0]:
            before = load_count[0]
            page.loadFinished.connect(on_load)
            if self._poll_wait(lambda: load_count[0] > before, 15):
                print("[cf_solver] post-CF carregat", file=sys.stderr)
            else:
                print("[cf_solver] AVÍS: post-CF no carregat", file=sys.stderr)
            page.loadFinished.disconnect(on_load)

        has_cf = "cf_clearance" in self._page_cookies
        print(f"[cf_solver] page ready, {len(self._page_cookies)} cookies, "
              f"cf_clearance={'sí' if has_cf else 'no'}", file=sys.stderr)

        self._page = page
        self._view = view
        self._page_ready = True

    def _destroy_page(self) -> None:
        if self._on_cookie is not None:
            try:
                self._ensure_profile().cookieStore().cookieAdded.disconnect(
                    self._on_cookie)
            except Exception:  # noqa: BLE001
                pass
            self._on_cookie = None
        if self._page is not None:
            from PySide6.QtCore import QUrl
            self._page.setUrl(QUrl("about:blank"))
            if self._view is not None:
                self._view.close()
                self._view.deleteLater()
            self._page.deleteLater()
        self._page = None
        self._view = None
        self._page_ready = False
        self._page_cookies = {}

    def _inject_cookies(self, cookies: dict) -> None:
        if not cookies or self._page is None:
            return
        from PySide6.QtNetwork import QNetworkCookie

        store = self._ensure_profile().cookieStore()
        origin = self._page.url()
        for name, value in cookies.items():
            if not name:
                continue
            c = QNetworkCookie(name.encode("utf-8"), str(value).encode("utf-8"))
            c.setPath("/")
            store.setCookie(c, origin)

    def _make_relative(self, url: str) -> str:
        if not url.startswith("http"):
            return url
        pr = urlparse(url)
        if self._page is not None:
            pp = urlparse(self._page.url().toString())
            strip = lambda h: h[4:] if h.startswith("www.") else h  # noqa: E731
            if strip(pr.netloc) == strip(pp.netloc):
                path = pr.path or "/"
                if pr.query:
                    path += "?" + pr.query
                return path
        return url

    # --- API pública (qualsevol fil) ---------------------------------------

    def _on_main(self, fn, timeout: float):
        from PySide6.QtCore import QThread
        from PySide6.QtWidgets import QApplication

        app = QApplication.instance()
        if app is None:
            raise _SolverError("no hi ha QApplication")
        if QThread.currentThread() is app.thread():
            return fn()

        event = threading.Event()
        box: list = [None]

        def _run() -> None:
            try:
                box[0] = fn()
            finally:
                event.set()

        QCoreApplication.postEvent(self._receiver, _CallEvent(_run))
        if not event.wait(timeout=timeout):
            raise _SolverError("timeout esperant el fil de GUI")
        return box[0]

    def solve(self, url: str, **kwargs) -> dict[str, str]:
        """Assegura la pàgina amb CF resolt i, opcionalment, fa el login.

        Retorna les cookies (inclòs ``__cf_ua__``) o ``{}`` si falla.
        """
        login = kwargs.get("login")
        with self._serial:
            try:
                return self._on_main(
                    lambda: self._do_solve(url, login=login),
                    _CF_TIMEOUT_S + _LOGIN_TIMEOUT_S + 20)
            except _SolverError as exc:
                print(f"[cf_solver] solve: {exc}", file=sys.stderr)
                return {}

    def _do_solve(self, url: str, *, login=None) -> dict[str, str]:
        p = urlparse(url)
        if p.scheme and p.netloc:
            self._base_url = f"{p.scheme}://{p.netloc}"
        try:
            self._ensure_page()
        except _SolverError as exc:
            print(f"[cf_solver] {exc}", file=sys.stderr)
            return {}

        ua = self._ensure_profile().httpUserAgent()

        if login:
            ok, text = self._do_login(*login)
            if not ok:
                print(f"[cf_solver] login fallat: {text[:120]!r}",
                      file=sys.stderr)
                return {}
            print("[cf_solver] login OK", file=sys.stderr)
            return {"__cf_ua__": ua, "__cf_login_ok__": "1",
                    "__cf_login_text__": text, **dict(self._page_cookies)}

        return {"__cf_ua__": ua, **dict(self._page_cookies)}

    def _do_login(self, username: str, password: str) -> tuple[bool, str]:
        js = (
            "window.__VOLGIN={status:0,text:'',ready:0};"
            "(function(){var st=window.__VOLGIN;var x=new XMLHttpRequest();"
            "x.open('POST','/ajax/aj_login_usuario.php',true);"
            "x.setRequestHeader('Content-Type',"
            "'application/x-www-form-urlencoded');"
            "x.setRequestHeader('x-requested-with','XMLHttpRequest');"
            "x.onload=function(){st.status=x.status;st.text=x.responseText;"
            "st.ready=1;};"
            "x.onerror=function(){st.status=-1;st.text='XHR error';st.ready=1;};"
            "x.send('usuario='+encodeURIComponent(" + json.dumps(username) + ")"
            "+'&contrasena='+encodeURIComponent(" + json.dumps(password) + ")"
            "+'&');})();"
        )
        self._page.runJavaScript(js)
        ready = self._poll_wait(
            lambda: int(self._js_sync(
                "window.__VOLGIN&&window.__VOLGIN.ready", 2.0) or 0) == 1,
            _LOGIN_TIMEOUT_S)
        if not ready:
            return False, "timeout"
        status = int(self._js_sync("window.__VOLGIN.status") or 0)
        text = str(self._js_sync("window.__VOLGIN.text") or "")
        return status == 200 and "&usuario=" in text, text

    def request(self, method: str, url: str, *, data=None, headers=None,
                files=None, cookies=None, timeout: float = 30.0) -> dict:
        """Petició HTTP via fetch dins la pàgina persistent."""
        with self._serial:
            try:
                return self._on_main(
                    lambda: self._do_request(
                        method, url, data=data, headers=headers, files=files,
                        cookies=cookies, timeout=timeout),
                    _CF_TIMEOUT_S + timeout + 20)
            except _SolverError as exc:
                print(f"[cf_solver] request: {exc}", file=sys.stderr)
                return {"status": -1, "content": b"", "error": str(exc)}

    def _do_request(self, method: str, url: str, *, data=None, headers=None,
                    files=None, cookies=None, timeout: float = 30.0,
                    retry: bool = True) -> dict:
        p = urlparse(url)
        if self._base_url is None and p.scheme and p.netloc:
            self._base_url = f"{p.scheme}://{p.netloc}"
        try:
            self._ensure_page()
        except _SolverError as exc:
            return {"status": -1, "content": b"", "error": str(exc)}

        if cookies:
            self._inject_cookies(cookies)

        result = self._do_xhr(method, url, data, headers, files, timeout)

        if result["status"] == 403 and retry:
            print("[cf_solver] 403, re-resolent el challenge…", file=sys.stderr)
            time.sleep(_RETRY_BACKOFF_S)
            self._destroy_page()
            try:
                self._ensure_page()
            except _SolverError as exc:
                return {"status": -1, "content": b"", "error": str(exc)}
            if cookies:
                self._inject_cookies(cookies)
            result = self._do_xhr(method, url, data, headers, files, timeout,
                                  retry=False)

        result["cookies"] = dict(self._page_cookies)
        return result

    def _do_xhr(self, method: str, url: str, data, headers: dict | None,
                files: dict | None, timeout: float, retry: bool = True) -> dict:
        rel_url = self._make_relative(url)
        timeout_ms = int(timeout * 1000)

        h_obj: dict[str, str] = {}
        for hn, hv in (headers or {}).items():
            hl = hn.lower()
            if hl in _FORBIDDEN:
                continue
            if files is not None and hl == "content-type":
                continue
            h_obj[hn] = hv

        if files:
            body_js = self._build_formdata_js(data, files)
            fetch_body = "fd"
        elif data is not None:
            encoded = urlencode(data) if isinstance(data, dict) else str(data)
            body_js, fetch_body = "", json.dumps(encoded)
        else:
            body_js, fetch_body = "", "null"

        var = "__VOXR"
        js = (
            f"window.{var}={{status:0,ready:0,err:null,b64:''}};"
            "(function(){var st=window." + var + ";"
            + body_js +
            "var ctrl=new AbortController();"
            f"var tid=setTimeout(function(){{ctrl.abort();}},{timeout_ms});"
            f"fetch({json.dumps(rel_url)},{{method:{json.dumps(method)},"
            f"headers:{json.dumps(h_obj)},body:{fetch_body},"
            "credentials:'same-origin',signal:ctrl.signal})"
            ".then(function(r){st.status=r.status;return r.arrayBuffer();})"
            ".then(function(b){var a=new Uint8Array(b);var p=[];"
            "for(var i=0;i<a.length;i+=32768)"
            "p.push(String.fromCharCode.apply(null,"
            "a.subarray(i,Math.min(i+32768,a.length))));"
            "st.b64=btoa(p.join(''));clearTimeout(tid);st.ready=1;})"
            ".catch(function(e){clearTimeout(tid);st.err=String(e);st.ready=1;});"
            "})();"
        )

        print(f"[cf_solver] {method} {rel_url[:90]}", file=sys.stderr)
        self._page.runJavaScript(js)

        status = None
        deadline = time.monotonic() + timeout + 5
        while time.monotonic() < deadline:
            state = self._js_sync(
                f"(function(){{var s=window.{var};"
                "return s?[s.status,s.ready,s.err?1:0]:[-1,0,0];})()", 3.0)
            if state and int(state[1]) == 1:
                if int(state[2]):
                    err = self._js_sync(f"window.{var}.err", 3.0)
                    print(f"[cf_solver] fetch error: {err}", file=sys.stderr)
                status = int(state[0])
                break

        if status is None:
            print(f"[cf_solver] {method} TIMEOUT", file=sys.stderr)
            return {"status": 0, "content": b""}

        total = int(self._js_sync(f"window.{var}.b64.length", 5.0) or 0)
        parts = [
            self._js_sync(f"window.{var}.b64.substr({i},{_READ_SLICE})", 10.0) or ""
            for i in range(0, total, _READ_SLICE)
        ]
        try:
            content = _b64.b64decode("".join(parts)) if total else b""
        except Exception:  # noqa: BLE001
            content = b""

        print(f"[cf_solver] {method} → {status}, {len(content)} bytes",
              file=sys.stderr)
        return {"status": status, "content": content}

    def _build_formdata_js(self, data, files: dict) -> str:
        lines = ["var fd=new FormData();"]
        for field, (fname, content, ctype) in files.items():
            enc = _b64.b64encode(content).decode("ascii")
            lines.append(
                f"(function(){{var b=atob({json.dumps(enc)});"
                "var a=new Uint8Array(b.length);"
                "for(var i=0;i<b.length;i++)a[i]=b.charCodeAt(i);"
                f"fd.append({json.dumps(field)},new Blob([a],"
                f"{{type:{json.dumps(ctype)}}}),{json.dumps(fname)});}})();"
            )
        if isinstance(data, dict):
            for name, value in data.items():
                lines.append(f"fd.append({json.dumps(name)},"
                             f"{json.dumps(str(value))});")
        return "".join(lines)


# --- API de mòdul -----------------------------------------------------------

def setup() -> None:
    """Registra solver i requester a client.py. Cridar des de app.py."""
    global _instance
    if not _webengine_ok():
        print("[cf_solver] QtWebEngine no disponible, s'usa curl_cffi",
              file=sys.stderr)
        return
    _instance = _Solver()

    import recomotor_conectors.marketplaces.ecooparts.client as ec
    ec.set_cf_solver(_solve)
    ec.set_cf_requester(_requester)


def _requester(method: str, url: str, **kwargs) -> dict:
    if _instance is None:
        return {"status": -1, "content": b"", "error": "solver no inicialitzat"}
    try:
        return _instance.request(method, url, **kwargs)
    except Exception as exc:  # noqa: BLE001
        print(f"[cf_solver] request excepció: {exc}", file=sys.stderr)
        return {"status": -1, "content": b"", "error": str(exc)}


def _solve(url: str, **kwargs) -> dict[str, str]:
    if _instance is None:
        print("[cf_solver] solver no inicialitzat", file=sys.stderr)
        return {}
    try:
        return _instance.solve(url, **kwargs)
    except Exception as exc:  # noqa: BLE001
        print(f"[cf_solver] solve excepció: {exc}", file=sys.stderr)
        return {}
