"""Resol challenges de Cloudflare usant QtWebEngine (ja inclòs amb PySide6).

Quan curl-cffi rep un 403 d'ecooparts.com, el solver obre la pàgina
en un QWebEngineView ocult, espera que Cloudflare resolgui el challenge
de JavaScript automàticament (~5 s), i retorna els cookies resultants
(incloent cf_clearance).

Quan es passa ``login=(username, password)``, el solver també fa el login
via XHR des de dins la pàgina (mateix TLS fingerprint que el challenge),
evitant que Cloudflare bloquegi el POST des de curl-cffi o httpx.

Requereix PySide6.QtWebEngineWidgets i una QApplication en execució.
El solver es registra a ``ec.set_cf_solver`` des de ``vo_tools/app.py``.
"""

from __future__ import annotations

import gc as _gc
import json
import sys
import threading
import time

from PySide6.QtCore import QCoreApplication, QEvent, QObject, QTimer

_CF_TIMEOUT_S = 20
_LOGIN_TIMEOUT_S = 10
_POLL_MS = 200
_CACHE_TTL_S = 25 * 60

_instance = None

# --- Cross-thread dispatch (compatible amb totes les versions de PySide6) ----

_CALL_EVENT_TYPE = QEvent.Type(QEvent.registerEventType())


class _CallEvent(QEvent):
    def __init__(self, fn):
        super().__init__(_CALL_EVENT_TYPE)
        self.fn = fn


class _EventReceiver(QObject):
    def customEvent(self, event):
        if isinstance(event, _CallEvent):
            QTimer.singleShot(0, event.fn)


def _webengine_ok() -> bool:
    try:
        from PySide6.QtWebEngineWidgets import QWebEngineView  # noqa: F401
        return True
    except ImportError:
        return False


class _Solver:
    """Creat al main thread; invocable des de qualsevol fil."""

    def __init__(self) -> None:
        self._cached: dict[str, str] = {}
        self._cache_time = 0.0
        self._serial = threading.Lock()
        self._profile = None
        self._receiver = _EventReceiver()
        # Persistent page state (per fer XHR amb el TLS fingerprint correcte)
        self._page = None
        self._view = None
        self._page_cookies: dict[str, str] = {}
        self._page_ready = False
        self._on_cookie = None
        self._on_load = None
        self._base_url: str | None = None
        self._poll_loop = None
        self._poll_timer = None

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
        ua = p.httpUserAgent()
        if "QtWebEngine" in ua:
            p.setHttpUserAgent(
                " ".join(tok for tok in ua.split()
                         if not tok.startswith("QtWebEngine")))
        self._profile = p
        return p

    def _poll_wait(self, check, timeout_s):
        """Bloqueja fins check() retorna True o timeout. GC-safe per PySide6."""
        from PySide6.QtCore import QEventLoop

        loop = QEventLoop()
        timer = QTimer()
        timer.setSingleShot(True)
        timer.timeout.connect(loop.quit)
        self._poll_loop = loop
        self._poll_timer = timer
        _gc.disable()
        try:
            deadline = time.monotonic() + timeout_s
            while time.monotonic() < deadline:
                if check():
                    return True
                timer.start(_POLL_MS)
                loop.exec()
        finally:
            _gc.enable()
            timer.stop()
            self._poll_loop = None
            self._poll_timer = None
        return False

    def solve(self, url: str, **kwargs) -> dict[str, str]:
        login = kwargs.get("login")
        with self._serial:
            if not login and self._cached and \
               (time.monotonic() - self._cache_time) < _CACHE_TTL_S:
                return dict(self._cached)

            from PySide6.QtCore import QThread
            from PySide6.QtWidgets import QApplication

            app = QApplication.instance()
            if app is None:
                return {}

            if QThread.currentThread() is app.thread():
                return self._do_solve(url, login=login)

            event = threading.Event()
            result: list[dict[str, str]] = [{}]

            def _run_on_main() -> None:
                result[0] = self._do_solve(url, login=login)
                event.set()

            timeout = _CF_TIMEOUT_S + _LOGIN_TIMEOUT_S + 5 if login \
                else _CF_TIMEOUT_S + 5
            QCoreApplication.postEvent(
                self._receiver, _CallEvent(_run_on_main))
            event.wait(timeout=timeout)
            return result[0]

    def _do_solve(self, url: str, *, login=None) -> dict[str, str]:
        from PySide6.QtCore import QUrl
        from PySide6.QtWebEngineCore import QWebEnginePage
        from PySide6.QtWebEngineWidgets import QWebEngineView

        profile = self._ensure_profile()
        cookies: dict[str, str] = {}
        solved = False
        ua = profile.httpUserAgent()

        print(f"[cf_solver] resolent {url} …", file=sys.stderr)

        def on_cookie(cookie) -> None:
            nonlocal solved
            name = bytes(cookie.name()).decode("utf-8", errors="replace")
            value = bytes(cookie.value()).decode("utf-8", errors="replace")
            cookies[name] = value
            if name == "cf_clearance":
                solved = True

        self._on_cookie = on_cookie
        store = profile.cookieStore()
        store.cookieAdded.connect(on_cookie)

        page = QWebEnginePage(profile)
        view = QWebEngineView()
        view.setPage(page)
        view.resize(640, 480)
        view.move(-10000, -10000)
        view.show()
        page.load(QUrl(url))

        self._poll_wait(lambda: solved, _CF_TIMEOUT_S)

        has_cf = "cf_clearance" in cookies
        print(f"[cf_solver] CF: {len(cookies)} cookies, "
              f"cf_clearance={'sí' if has_cf else 'no'}", file=sys.stderr)

        if login:
            username, password = login
            cookies.update(
                self._do_login(page, username, password))

        store.cookieAdded.disconnect(on_cookie)
        self._on_cookie = None
        page.setUrl(QUrl("about:blank"))
        view.close()
        view.deleteLater()
        page.deleteLater()

        if cookies:
            cookies["__cf_ua__"] = ua
            self._cached = dict(cookies)
            self._cache_time = time.monotonic()

        return cookies

    def _do_login(self, page, username: str, password: str) -> dict[str, str]:
        """Fa login via XHR des de dins la pàgina (mateix TLS fingerprint)."""
        u_json = json.dumps(username)
        p_json = json.dumps(password)

        js = f"""
        (function() {{
            var xhr = new XMLHttpRequest();
            xhr.open('POST', '/ajax/aj_login_usuario.php', true);
            xhr.setRequestHeader('Content-Type',
                                 'application/x-www-form-urlencoded');
            xhr.setRequestHeader('x-requested-with', 'XMLHttpRequest');
            xhr.onload = function() {{
                document.title = '__XRLOGIN__:' + JSON.stringify(
                    {{s: xhr.status, t: xhr.responseText}});
            }};
            xhr.onerror = function() {{
                document.title = '__XRLOGIN__:' + JSON.stringify(
                    {{s: -1, t: 'XHR error'}});
            }};
            var u = encodeURIComponent({u_json});
            var p = encodeURIComponent({p_json});
            xhr.send('usuario=' + u + '&contrasena=' + p + '&');
        }})();
        """

        print("[cf_solver] login XHR …", file=sys.stderr)

        login_result = [None]

        def _on_title(title):
            if title.startswith("__XRLOGIN__:"):
                try:
                    login_result[0] = json.loads(title[12:])
                except Exception:  # noqa: BLE001
                    pass

        self._on_load = _on_title
        page.titleChanged.connect(_on_title)
        page.runJavaScript(js)

        result: dict[str, str] = {}
        self._poll_wait(lambda: login_result[0] is not None, _LOGIN_TIMEOUT_S)

        try:
            page.titleChanged.disconnect(_on_title)
        except Exception:  # noqa: BLE001
            pass
        self._on_load = None

        if login_result[0] is not None:
            r = login_result[0]
            status_code = int(r.get("s", 0))
            text = str(r.get("t", ""))
            print(f"[cf_solver] login HTTP {status_code}, "
                  f"resp={text[:80]!r}", file=sys.stderr)
            if status_code == 200 and "&usuario=" in text:
                result["__cf_login_ok__"] = "1"
                result["__cf_login_text__"] = text

        if not result:
            print("[cf_solver] login no reeixit", file=sys.stderr)

        return result

    # --- Persistent page + XHR proxy ------------------------------------------

    def _ensure_page(self, base_url: str) -> None:
        """Persistent page amb CF resolt. Reutilitza si ja existeix."""
        if self._page is not None and self._page_ready:
            return

        self._destroy_page()

        from PySide6.QtCore import QUrl
        from PySide6.QtWebEngineCore import QWebEnginePage
        from PySide6.QtWebEngineWidgets import QWebEngineView

        profile = self._ensure_profile()
        solved = False
        load_count = [0]

        print(f"[cf_solver] pàgina persistent per {base_url} …",
              file=sys.stderr)

        def on_cookie(cookie):
            nonlocal solved
            name = bytes(cookie.name()).decode("utf-8", errors="replace")
            value = bytes(cookie.value()).decode("utf-8", errors="replace")
            self._page_cookies[name] = value
            if name == "cf_clearance":
                solved = True

        def on_load(ok):
            load_count[0] += 1
            print(f"[cf_solver] loadFinished #{load_count[0]} ok={ok}",
                  file=sys.stderr)

        self._on_cookie = on_cookie
        self._on_load = on_load
        store = profile.cookieStore()
        store.cookieAdded.connect(on_cookie)

        page = QWebEnginePage(profile)
        page.loadFinished.connect(on_load)
        view = QWebEngineView()
        view.setPage(page)
        view.resize(640, 480)
        view.move(-10000, -10000)
        view.show()
        page.load(QUrl(base_url))

        start = time.monotonic()

        def _page_loaded():
            if solved:
                return True
            if load_count[0] > 0 and (time.monotonic() - start) > 5:
                print("[cf_solver] pàgina carregada sense CF challenge",
                      file=sys.stderr)
                return True
            return False

        self._poll_wait(_page_loaded, _CF_TIMEOUT_S)

        if solved:
            loads_before = load_count[0]
            self._poll_wait(lambda: load_count[0] > loads_before, 15)
            if load_count[0] > loads_before:
                print("[cf_solver] pàgina post-CF carregada", file=sys.stderr)
            else:
                print("[cf_solver] AVÍS: post-CF loadFinished no rebut",
                      file=sys.stderr)

        page.loadFinished.disconnect(on_load)
        self._on_load = None

        page_url = page.url().toString()
        has_cf = "cf_clearance" in self._page_cookies
        print(f"[cf_solver] persistent: {len(self._page_cookies)} cookies, "
              f"cf_clearance={'sí' if has_cf else 'no'}, "
              f"url={page_url}", file=sys.stderr)

        self._page = page
        self._view = view
        self._page_ready = True

    def _destroy_page(self) -> None:
        if self._on_cookie is not None:
            try:
                store = self._ensure_profile().cookieStore()
                store.cookieAdded.disconnect(self._on_cookie)
            except Exception:  # noqa: BLE001
                pass
            self._on_cookie = None
        if self._page is not None:
            from PySide6.QtCore import QUrl
            self._page.setUrl(QUrl("about:blank"))
            self._view.close()
            self._view.deleteLater()
            self._page.deleteLater()
            self._page = None
            self._view = None
        self._page_ready = False
        self._page_cookies = {}

    def _inject_cookies(self, cookies: dict) -> None:
        """Inject cookies into the browser's cookie store."""
        if not cookies or self._page is None:
            return
        from PySide6.QtCore import QUrl
        from PySide6.QtNetwork import QNetworkCookie

        store = self._ensure_profile().cookieStore()
        origin = self._page.url()
        for name, value in cookies.items():
            if name.startswith("__") or not name:
                continue
            c = QNetworkCookie(name.encode("utf-8"), value.encode("utf-8"))
            c.setPath("/")
            store.setCookie(c, origin)

    def _make_relative(self, url: str) -> str:
        """Absolute URL → relative for same-origin XHR."""
        if not url.startswith("http"):
            return url
        from urllib.parse import urlparse
        pr = urlparse(url)
        if self._page:
            pp = urlparse(self._page.url().toString())
            def _strip(h):
                return h[4:] if h.startswith("www.") else h
            if _strip(pr.netloc) == _strip(pp.netloc):
                p = pr.path or "/"
                if pr.query:
                    p += "?" + pr.query
                return p
        return url

    def request(self, method: str, url: str, *, data=None, headers=None,
                files=None, cookies=None, timeout: float = 30.0) -> dict:
        """Petició HTTP via XHR a la pàgina persistent."""
        with self._serial:
            from PySide6.QtCore import QThread
            from PySide6.QtWidgets import QApplication

            app = QApplication.instance()
            if app is None:
                return {"status": -1, "content": b"", "cookies": {}}

            if QThread.currentThread() is app.thread():
                return self._do_request(method, url, data=data,
                                        headers=headers, files=files,
                                        cookies=cookies, timeout=timeout)

            event = threading.Event()
            result = [{"status": -1, "content": b"", "cookies": {}}]

            def _run():
                result[0] = self._do_request(method, url, data=data,
                                             headers=headers, files=files,
                                             cookies=cookies, timeout=timeout)
                event.set()

            QCoreApplication.postEvent(
                self._receiver, _CallEvent(_run))
            event.wait(timeout=_CF_TIMEOUT_S + timeout + 30)
            return result[0]

    def _do_request(self, method: str, url: str, *, data=None,
                    headers=None, files=None, cookies=None,
                    timeout: float = 30.0) -> dict:
        from urllib.parse import urlparse

        if self._base_url is None:
            p = urlparse(url)
            self._base_url = f"{p.scheme}://{p.netloc}"

        self._ensure_page(self._base_url)

        if self._page is not None:
            actual = self._page.url().toString()
            ap = urlparse(actual)
            if ap.netloc:
                self._base_url = f"{ap.scheme}://{ap.netloc}"
            elif actual in ("about:blank", ""):
                print("[cf_solver] pàgina a about:blank, recreant…",
                      file=sys.stderr)
                self._page_ready = False
                self._ensure_page(self._base_url)

        if cookies:
            self._inject_cookies(cookies)

        result = self._do_xhr(method, url, data, headers, files, timeout)

        if result["status"] == 403:
            print("[cf_solver] XHR 403, re-resolent CF…", file=sys.stderr)
            self._page_ready = False
            self._ensure_page(self._base_url)
            if cookies:
                self._inject_cookies(cookies)
            result = self._do_xhr(method, url, data, headers, files, timeout)

        result["cookies"] = dict(self._page_cookies)
        return result

    def _do_xhr(self, method: str, url: str, data, headers: dict | None,
                files: dict | None, timeout: float) -> dict:
        import base64 as b64mod

        page = self._page
        rel_url = self._make_relative(url)
        timeout_ms = int(timeout * 1000)

        _FORBIDDEN = frozenset((
            "cookie", "host", "connection", "content-length",
            "origin", "referer", "user-agent", "accept-encoding",
        ))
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
            if isinstance(data, dict):
                from urllib.parse import urlencode
                encoded = urlencode(data)
            else:
                encoded = str(data)
            body_js = ""
            fetch_body = json.dumps(encoded)
        else:
            body_js = ""
            fetch_body = "null"

        _CK = 2000

        b64_encode_js = (
            "var a=new Uint8Array(buf);"
            "var p=[];for(var i=0;i<a.length;i+=32768)"
            "p.push(String.fromCharCode.apply(null,"
            "a.subarray(i,Math.min(i+32768,a.length))));"
            "var b64=btoa(p.join(''));"
        )

        chunk_send_js = (
            f"var CK={_CK};"
            "var n=Math.ceil(b64.length/CK)||1;"
            "var ci=0;"
            "function _nx(){"
            "if(ci<n){"
            "document.title='__XRC:'+ci+':'+n+':'+__s+':'"
            "+b64.substring(ci*CK,(ci+1)*CK);"
            "ci++;setTimeout(_nx,1);"
            "}}"
            "_nx();"
        )

        js = (
            "(function(){"
            f"{body_js}"
            f"var ctrl=new AbortController();"
            f"var tid=setTimeout(function(){{ctrl.abort();}},{timeout_ms});"
            "var __s=0;"
            f"fetch({json.dumps(rel_url)},{{"
            f"method:{json.dumps(method)},"
            f"headers:{json.dumps(h_obj)},"
            f"body:{fetch_body},"
            "credentials:'same-origin',"
            "signal:ctrl.signal"
            "}).then(function(r){"
            "__s=r.status;"
            "return r.arrayBuffer();"
            "}).then(function(buf){"
            f"{b64_encode_js}"
            "clearTimeout(tid);"
            f"{chunk_send_js}"
            "}).catch(function(e){"
            "clearTimeout(tid);"
            "document.title='__XRE:'+String(e);"
            "});"
            "})();"
        )

        page_url = page.url().toString()
        print(f"[cf_solver] fetch {method} {rel_url[:80]} "
              f"(page={page_url[:60]})", file=sys.stderr)

        xr_chunks: dict[int, str] = {}
        xr_meta: list[int | None] = [None, None]
        xr_error = [None]

        def _on_title(title):
            if title.startswith("__XRC:"):
                parts = title[6:].split(":", 3)
                if len(parts) == 4:
                    xr_chunks[int(parts[0])] = parts[3]
                    xr_meta[0] = int(parts[1])
                    xr_meta[1] = int(parts[2])
            elif title.startswith("__XRE:"):
                xr_error[0] = title[6:]

        def _xr_done():
            if xr_error[0] is not None:
                return True
            return xr_meta[0] is not None and len(xr_chunks) >= xr_meta[0]

        self._on_load = _on_title
        page.titleChanged.connect(_on_title)
        page.runJavaScript(js)

        status = 0
        completed = False

        self._poll_wait(_xr_done, timeout + 2)

        try:
            page.titleChanged.disconnect(_on_title)
        except Exception:  # noqa: BLE001
            pass
        self._on_load = None

        b64_data = ""
        if xr_error[0] is not None:
            print(f"[cf_solver] fetch error: {xr_error[0]}", file=sys.stderr)
        elif xr_meta[0] is not None and len(xr_chunks) >= xr_meta[0]:
            status = xr_meta[1] or 0
            b64_data = "".join(xr_chunks[i] for i in range(xr_meta[0]))
            completed = True

        try:
            content = b64mod.b64decode(b64_data) if b64_data else b""
        except Exception:  # noqa: BLE001
            content = b""

        if not completed:
            print(f"[cf_solver] fetch {method} TIMEOUT (no title signal)",
                  file=sys.stderr)
        print(f"[cf_solver] fetch {method} → {status}, "
              f"{len(content)} bytes", file=sys.stderr)

        page.runJavaScript("document.title='ecooparts';")

        return {"status": status, "content": content}

    def _build_formdata_js(self, data, files: dict) -> str:
        import base64 as b64mod

        lines = ["var fd=new FormData();"]
        for field, (fname, content, ctype) in files.items():
            b64 = b64mod.b64encode(content).decode("ascii")
            lines.append(
                f"(function(){{var b=atob({json.dumps(b64)});"
                f"var a=new Uint8Array(b.length);"
                f"for(var i=0;i<b.length;i++)a[i]=b.charCodeAt(i);"
                f"fd.append({json.dumps(field)},"
                f"new Blob([a],{{type:{json.dumps(ctype)}}}),{json.dumps(fname)});"
                f"}})();"
            )
        if isinstance(data, dict):
            for name, value in data.items():
                lines.append(
                    f"fd.append({json.dumps(name)},{json.dumps(str(value))});")
        return "".join(lines)


def setup() -> None:
    """Registra el requester XHR a ``ec.set_cf_requester``. Cridar des de app.py."""
    global _instance
    if not _webengine_ok():
        return
    _instance = _Solver()

    import recomotor_conectors.marketplaces.ecooparts.client as ec
    ec.set_cf_requester(_requester)


def _requester(method: str, url: str, **kwargs) -> dict:
    """Fa peticions HTTP via XHR a la pàgina persistent de QtWebEngine."""
    if _instance is None:
        return {"status": -1, "content": b"", "cookies": {}}
    try:
        return _instance.request(method, url, **kwargs)
    except Exception as exc:  # noqa: BLE001
        print(f"[cf_solver] request excepció: {exc}", file=sys.stderr)
        return {"status": -1, "content": b"", "cookies": {}}


def _solve(url: str, **kwargs) -> dict[str, str]:
    if _instance is None:
        print("[cf_solver] _instance és None, solver no inicialitzat",
              file=sys.stderr)
        return {}
    try:
        return _instance.solve(url, **kwargs)
    except Exception as exc:  # noqa: BLE001
        print(f"[cf_solver] excepció: {exc}", file=sys.stderr)
        return {}
