#!/usr/bin/env python3
"""G3MINI Uploader — application factory."""
import eventlet
eventlet.monkey_patch()
import logging
import os
import secrets
import threading
import time as _time
from datetime import timedelta
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from flask import Flask

# ── Simple scan-endpoint rate-limiter (in-memory, per IP) ────────────────────
_rl_lock = threading.Lock()
_rl_hits: dict[str, list[float]] = {}

def _rl_blocked(ip: str, endpoint: str, max_req: int = 5, window: float = 60.0) -> bool:
    key = f"{ip}:{endpoint}"
    now = _time.time()
    with _rl_lock:
        hits = [h for h in _rl_hits.get(key, []) if now - h < window]
        if len(hits) >= max_req:
            _rl_hits[key] = hits
            return True
        hits.append(now)
        _rl_hits[key] = hits
        # Purge stale entries for all other keys to prevent unbounded dict growth
        stale = [k for k, v in _rl_hits.items() if k != key and not any(now - h < window for h in v)]
        for k in stale:
            del _rl_hits[k]
        return False

os.environ.setdefault("EVENTLET_TESTS", "1")

logging.getLogger("werkzeug").setLevel(logging.WARNING)
logging.getLogger("engineio").setLevel(logging.WARNING)
logging.getLogger("socketio").setLevel(logging.WARNING)


def _configure_file_logging() -> None:
    from core.conf import LOGS_APP_DIR, masquer

    class FormatMasque(logging.Formatter):
        """Masque les clés du message et de la trace (une erreur ``requests`` porte l'URL)."""

        def format(self, record):
            try:
                return masquer(super().format(record))
            except Exception:
                # ``logging`` écrirait sinon le message brut sur la sortie d'erreur
                return (f"{self.formatTime(record, self.datefmt)} {record.levelname} {record.name} "
                        "— message non affiché : il n'a pas pu être mis en forme sans risque")

    log_file = LOGS_APP_DIR / "app.log"
    handler = RotatingFileHandler(
        log_file, maxBytes=5 * 1024 * 1024, backupCount=3, encoding="utf-8"
    )
    handler.setLevel(logging.INFO)
    handler.setFormatter(FormatMasque(
        "%(asctime)s %(levelname)-8s %(name)s — %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    ))
    root = logging.getLogger()
    if root.level == logging.WARNING:
        root.setLevel(logging.INFO)
    root.addHandler(handler)


def _load_secret_key() -> str:
    key_file = Path(__file__).parent / ".secret_key"
    if key_file.exists():
        k = key_file.read_text().strip()
        if k:
            return k
    k = secrets.token_hex(32)
    try:
        fd = os.open(key_file, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with open(fd, "w") as fichier:
            fichier.write(k)
    except OSError:
        pass
    return k


def create_app() -> "Flask":
    from flask import Flask
    from extensions import socketio

    _configure_file_logging()
    from core.droits import corriger_droits
    corriger_droits()
    from core.auth import avertir_reglage_inconnu
    avertir_reglage_inconnu()

    app = Flask(__name__, template_folder="templates", static_folder="static")
    app.config["SECRET_KEY"] = os.environ.get("U3D_SECRET_KEY") or _load_secret_key()
    from core.auth import SessionsPerimeesMuettes
    app.session_interface = SessionsPerimeesMuettes()
    # Le cookie n'accompagne pas les requêtes envoyées par un autre site. Pas de
    # « Secure » : il empêcherait la connexion en http sur un réseau local.
    app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
    app.config["PERMANENT_SESSION_LIFETIME"] = timedelta(days=30)

    try:
        import eventlet
        async_mode = "eventlet"
    except ImportError:
        async_mode = "threading"

    from core.origine import METHODES_SANS_EFFET, avertir_ouverture, refuser, socket_autorise
    avertir_ouverture()
    # Socket.IO est servi avant Flask : ``_autre_site`` plus bas ne le voit pas
    socketio.init_app(
        app,
        cors_allowed_origins=socket_autorise,
        async_mode=async_mode,
    )

    # ── Blueprints ────────────────────────────────────────────────────────────
    from routes.pages      import bp as pages_bp
    from routes.jobs       import bp as jobs_bp
    from routes.history    import bp as history_bp
    from routes.settings   import bp as settings_bp
    from routes.stats      import bp as stats_bp
    from routes.status     import bp as status_bp
    from routes.watcher_bp import bp as watcher_bp
    from routes.automanage import bp as automanage_bp

    app.register_blueprint(pages_bp)
    app.register_blueprint(jobs_bp)
    app.register_blueprint(history_bp)
    app.register_blueprint(settings_bp)
    app.register_blueprint(stats_bp)
    app.register_blueprint(status_bp)
    app.register_blueprint(watcher_bp)
    app.register_blueprint(automanage_bp)

    from routes.auth_bp import bp as auth_bp
    app.register_blueprint(auth_bp)

    from routes.health        import bp as health_bp
    from routes.autoscan_bp   import bp as autoscan_bp
    from routes.rss_bp        import bp as rss_bp
    from routes.inventory_bp  import bp as inventory_bp
    app.register_blueprint(health_bp)
    app.register_blueprint(autoscan_bp)
    app.register_blueprint(rss_bp)
    app.register_blueprint(inventory_bp)

    # ── Background services ───────────────────────────────────────────────────
    import core.autoscan  # noqa: F401 — starts auto-scan background thread
    from core.rss import start_rss_poller
    start_rss_poller()

    # ── Socket.IO handlers ────────────────────────────────────────────────────
    import sockets  # noqa: F401 — registers @socketio.on decorators

    from flask import request as _req

    _RATE_LIMITED_SCAN_PATHS = frozenset({"/api/scan", "/api/scan/duplicates", "/api/scan/tmdb"})

    @app.before_request
    def _autre_site():
        # Avant tout le reste, même sans mot de passe
        if _req.method not in METHODES_SANS_EFFET and refuser(_req.environ):
            from flask import jsonify
            return jsonify({"ok": False, "error": "other_site"}), 403

    @app.before_request
    def _scan_rate_limit():
        if _req.path in _RATE_LIMITED_SCAN_PATHS and _req.method == "POST":
            from core.auth import _get_ip
            if _rl_blocked(_get_ip(), _req.path):
                from flask import jsonify
                return jsonify({"error": "Too many requests — retry in 60 s"}), 429

    @app.before_request
    def _auth_guard():
        from flask import jsonify, redirect, render_template, url_for
        from core.auth import etat_acces, session_valide
        etat = etat_acces()
        if etat == "libre":
            return
        path = _req.path
        # Always allow: health endpoint, static assets, and Socket.IO transport
        # (access is enforced in the Socket.IO handlers)
        if path == "/api/health" or path.startswith(("/static/", "/socket.io/")):
            return
        api = (path.startswith("/api/") or _req.is_json
               or "application/json" in _req.headers.get("Accept", ""))
        if etat == "illisible":
            if api:
                return jsonify({"error": "config_unreadable"}), 503
            return render_template("config_error.html"), 503
        if etat == "a_creer":
            # Nothing but the creation screen until a password exists
            if path in ("/setup", "/api/auth/setup"):
                return
            if api:
                return jsonify({"error": "setup_required"}), 401
            return redirect(url_for("auth.setup_page"))
        if session_valide() or path == "/login" or path.startswith("/api/auth/"):
            return
        # API / JSON → 401
        if api:
            return jsonify({"error": "Unauthorized"}), 401
        # Pages → redirect to login
        return redirect(url_for("auth.login_page", next=path))

    # ── Jinja2 context: server-side auth state injected into every template ──
    @app.context_processor
    def _auth_ctx():
        from core.auth import etat_acces, session_valide
        from core.nom import NOM, VERSION
        etat = etat_acces()
        return {"show_logout_btn": etat == "protege" and session_valide(),
                "auth_disabled": etat == "libre", "nom": NOM, "version": VERSION}

    # ── Security headers (#18 CSP) ────────────────────────────────────────────
    @app.after_request
    def _security_headers(response):
        # Content-Security-Policy — allow inline scripts (onclick="")
        csp = (
            "default-src 'self'; "
            "script-src 'self' 'unsafe-inline'; "
            "style-src 'self' 'unsafe-inline'; "
            "img-src 'self' data: blob:; "
            "connect-src 'self' ws: wss:; "
            "font-src 'self'; "
            "worker-src blob:;"
        )
        response.headers.setdefault("Content-Security-Policy", csp)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
        response.headers.setdefault("Referrer-Policy", "same-origin")
        return response

    return app


if __name__ == "__main__":
    import argparse
    from core.nom import NOM
    ap = argparse.ArgumentParser(description=NOM)
    ap.add_argument("--host",  default=os.environ.get("U3D_WEB_HOST", "0.0.0.0"))
    ap.add_argument("--port",  default=int(os.environ.get("U3D_WEB_PORT", "5000")), type=int)
    ap.add_argument("--debug", action="store_true")
    ap.add_argument("--cert", default=os.environ.get("U3D_TLS_CERT", ""))
    ap.add_argument("--key",  default=os.environ.get("U3D_TLS_KEY", ""))
    args = ap.parse_args()

    from extensions import socketio
    application = create_app()

    try:
        import eventlet
        async_mode = "eventlet"
    except ImportError:
        async_mode = "threading"

    run_kwargs: dict = {
        "host":                  args.host,
        "port":                  args.port,
        "debug":                 args.debug,
        "use_reloader":          False,
        "allow_unsafe_werkzeug": (async_mode == "threading"),
    }
    if args.cert and args.key:
        print(f"[TLS] Mode HTTPS — cert={args.cert}  key={args.key}  async={async_mode}", flush=True)
        if async_mode == "eventlet":
            # eventlet.wrap_ssl() expects certfile/keyfile
            run_kwargs["certfile"] = args.cert
            run_kwargs["keyfile"]  = args.key
            # Python 3.13 raises ssl.SSLError(errno.ENOTCONN, "Closed before TLS handshake
            # with data in recv buffer") when a client closes before the handshake completes.
            # eventlet does not include ENOTCONN in ACCEPT_ERRNO so it re-raises and crashes
            # the server. Wrap eventlet.wsgi.server so accept() retries on these transient errors.
            import errno as _errno
            import ssl as _ssl
            import eventlet.wsgi as _ewsgi
            _orig_wsgi_server = _ewsgi.server
            def _tls_resilient_server(sock, *a, **kw):
                class _SafeAccept:
                    def __init__(self, s): self.__dict__["_s"] = s
                    def accept(self):
                        while True:
                            try:
                                return self._s.accept()
                            except _ssl.SSLError as e:
                                if getattr(e, "errno", None) not in (_errno.ENOTCONN, _errno.ECONNRESET):
                                    raise
                    def __getattr__(self, n): return getattr(self._s, n)
                    def __setattr__(self, n, v): setattr(self._s, n, v)
                return _orig_wsgi_server(_SafeAccept(sock), *a, **kw)
            _ewsgi.server = _tls_resilient_server
            
            _orig_handle = _ewsgi.HttpProtocol.handle
            def _safe_handle(self):
                try:
                    _orig_handle(self)
                except _ssl.SSLError:
                    pass
            _ewsgi.HttpProtocol.handle = _safe_handle
        else:
            # Werkzeug/threading expects ssl_context as a (cert, key) tuple
            run_kwargs["ssl_context"] = (args.cert, args.key)
    else:
        print(f"[TLS] Mode HTTP (cert='{args.cert}' key='{args.key}') — TLS désactivé", flush=True)
    socketio.run(application, **run_kwargs)
