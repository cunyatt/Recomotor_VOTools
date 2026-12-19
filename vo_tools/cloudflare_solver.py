"""Resol challenges de Cloudflare usant QtWebEngine (ja inclòs amb PySide6).

Quan curl-cffi rep un 403 d'ecooparts.com, el solver obre la pàgina
en un QWebEngineView ocult, espera que Cloudflare resolgui el challenge
de JavaScript automàticament (~5 s), i retorna els cookies resultants
(incloent cf_clearance) perquè curl-cffi els pugui usar.

Requereix PySide6.QtWebEngineWidgets i una QApplication en execució.
El solver es registra a ``ec.set_cf_solver`` des de ``vo_tools/app.py``.
"""

from __future__ import annotations

import sys
import threading
import time

_CF_TIMEOUT_S = 20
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

    def solve(self, url: str) -> dict[str, str]:
        with self._serial:
            if self._cached and (time.monotonic() - self._cache_time) < _CACHE_TTL_S:
                return dict(self._cached)

            from PySide6.QtCore import QThread
            from PySide6.QtWidgets import QApplication

            app = QApplication.instance()
            if app is None:
                return {}

            if QThread.currentThread() is app.thread():
                return self._do_solve(url)

            event = threading.Event()
            result: list[dict[str, str]] = [{}]

            def _run_on_main() -> None:
                result[0] = self._do_solve(url)
                event.set()

            from PySide6.QtCore import QMetaObject, Qt

            QMetaObject.invokeMethod(
                app, _run_on_main, Qt.ConnectionType.QueuedConnection)
            event.wait(timeout=_CF_TIMEOUT_S + 5)
            return result[0]

    def _do_solve(self, url: str) -> dict[str, str]:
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

        store.cookieAdded.disconnect(on_cookie)
        page.setUrl(QUrl("about:blank"))
        view.close()
        view.deleteLater()
        page.deleteLater()

        has_cf = "cf_clearance" in cookies
        print(f"[cf_solver] resultat: {len(cookies)} cookies, "
              f"cf_clearance={'sí' if has_cf else 'no'}", file=sys.stderr)

        if cookies:
            cookies["__cf_ua__"] = ua
            self._cached = dict(cookies)
            self._cache_time = time.monotonic()

        return cookies


def setup() -> None:
    """Registra el solver a ``ec.set_cf_solver``. Cridar des de app.py."""
    global _instance
    if not _webengine_ok():
        return
    _instance = _Solver()

    import recomotor_conectors.marketplaces.ecooparts.client as ec
    ec.set_cf_solver(_solve)


def _solve(url: str) -> dict[str, str]:
    if _instance is None:
        print("[cf_solver] _instance és None, solver no inicialitzat", file=sys.stderr)
        return {}
    try:
        return _instance.solve(url)
    except Exception as exc:  # noqa: BLE001
        print(f"[cf_solver] excepció: {exc}", file=sys.stderr)
        return {}
