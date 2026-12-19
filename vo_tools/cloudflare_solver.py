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

import json
import sys
import threading
import time

_CF_TIMEOUT_S = 20
_LOGIN_TIMEOUT_S = 10
_POLL_MS = 200
_CACHE_TTL_S = 25 * 60

_instance = None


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

            from PySide6.QtCore import QMetaObject, Qt

            timeout = _CF_TIMEOUT_S + _LOGIN_TIMEOUT_S + 5 if login \
                else _CF_TIMEOUT_S + 5
            QMetaObject.invokeMethod(
                app, _run_on_main, Qt.ConnectionType.QueuedConnection)
            event.wait(timeout=timeout)
            return result[0]

    def _do_solve(self, url: str, *, login=None) -> dict[str, str]:
        from PySide6.QtCore import QEventLoop, QTimer, QUrl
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

        store = profile.cookieStore()
        store.cookieAdded.connect(on_cookie)

        page = QWebEnginePage(profile)
        view = QWebEngineView()
        view.setPage(page)
        view.resize(640, 480)
        view.move(-10000, -10000)
        view.show()
        page.load(QUrl(url))

        loop = QEventLoop()
        deadline = time.monotonic() + _CF_TIMEOUT_S
        while time.monotonic() < deadline and not solved:
            QTimer.singleShot(_POLL_MS, loop.quit)
            loop.exec()

        has_cf = "cf_clearance" in cookies
        print(f"[cf_solver] CF: {len(cookies)} cookies, "
              f"cf_clearance={'sí' if has_cf else 'no'}", file=sys.stderr)

        if login:
            username, password = login
            cookies.update(
                self._do_login(page, loop, username, password))

        store.cookieAdded.disconnect(on_cookie)
        page.setUrl(QUrl("about:blank"))
        view.close()
        view.deleteLater()
        page.deleteLater()

        if cookies:
            cookies["__cf_ua__"] = ua
            self._cached = dict(cookies)
            self._cache_time = time.monotonic()

        return cookies

    def _do_login(self, page, loop, username: str, password: str) -> dict[str, str]:
        """Fa login via XHR des de dins la pàgina (mateix TLS fingerprint)."""
        from PySide6.QtCore import QTimer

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
                window.__cf_login_status = xhr.status;
                window.__cf_login_text = xhr.responseText;
            }};
            xhr.onerror = function() {{
                window.__cf_login_status = -1;
                window.__cf_login_text = 'XHR error';
            }};
            var u = encodeURIComponent({u_json});
            var p = encodeURIComponent({p_json});
            xhr.send('usuario=' + u + '&contrasena=' + p + '&');
        }})();
        """

        print("[cf_solver] login XHR …", file=sys.stderr)
        page.runJavaScript(js)

        result: dict[str, str] = {}
        deadline = time.monotonic() + _LOGIN_TIMEOUT_S

        while time.monotonic() < deadline:
            QTimer.singleShot(_POLL_MS, loop.quit)
            loop.exec()

            done = [False]
            status = [0]
            text = [""]

            def _check_status(val):
                status[0] = int(val) if val else 0
                done[0] = status[0] != 0

            page.runJavaScript(
                "window.__cf_login_status || 0", _check_status)
            QTimer.singleShot(100, loop.quit)
            loop.exec()

            if not done[0]:
                continue

            def _get_text(val):
                text[0] = str(val) if val else ""

            page.runJavaScript(
                "window.__cf_login_text || ''", _get_text)
            QTimer.singleShot(100, loop.quit)
            loop.exec()

            print(f"[cf_solver] login HTTP {status[0]}, "
                  f"resp={text[0][:80]!r}", file=sys.stderr)

            if status[0] == 200 and "&usuario=" in text[0]:
                result["__cf_login_ok__"] = "1"
                result["__cf_login_text__"] = text[0]
            break

        if not result:
            print("[cf_solver] login no reeixit", file=sys.stderr)

        return result


def setup() -> None:
    """Registra el solver a ``ec.set_cf_solver``. Cridar des de app.py."""
    global _instance
    if not _webengine_ok():
        return
    _instance = _Solver()

    import recomotor_conectors.marketplaces.ecooparts.client as ec
    ec.set_cf_solver(_solve)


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
