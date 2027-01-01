"""Service connectivity checks with 30-second TTL cache."""
import contextlib
import io
import json
import shutil
import socket as _socket
import threading
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from urllib.parse import urlsplit

from core.conf import (
    CHAMP_REFUSE, UNIT3DBOT_JSON, VENV_BIN, completer_unit3dbot,
    load_unit3dbot, load_web_config, masquer,
)
from core.nom import VERSION

# 30-second result cache — protected by a lock to prevent double-fetch under concurrent requests
_STATUS_CACHE: dict = {"ts": 0.0, "result": None, "tour": 0}
_STATUS_TTL   = 30.0
_tour = 0   # avance à chaque enregistrement des réglages
_STATUS_LOCK  = threading.Lock()


def oublier() -> None:
    """Réglages changés : tout revérifier à la prochaine lecture."""
    global _tour
    _tour += 1


def _ms(t0: float) -> int:
    return round((time.time() - t0) * 1000)


def _check_source(web_cfg: dict) -> dict:
    t0  = time.time()
    src = web_cfg.get("source_folder", "")
    if not src:
        return {"id": "source", "status": "warn", "detail": "", "ms": None}
    p  = Path(src)
    ok = p.exists() and p.is_dir() and p.stat()
    return {"id": "source", "status": "ok" if ok else "error", "detail": src, "ms": _ms(t0)}


def _check_binary() -> dict:
    import os
    t0 = time.time()
    if VENV_BIN.exists() and os.access(str(VENV_BIN), os.X_OK):
        bin_path = str(VENV_BIN)
    else:
        bin_path = shutil.which("unit3dup") or ""
    if not bin_path:
        return {"id": "unit3dup", "status": "error", "detail": "unit3dup introuvable", "ms": _ms(t0)}
    # Livré avec le dashboard : même version, rien à lancer pour la connaître
    return {"id": "unit3dup", "status": "ok", "detail": f"v{VERSION}", "ms": _ms(t0)}


def _essayer_fichier() -> None:
    """Relit le fichier, comme chaque envoi (``charger_cli()`` garde la dernière lecture)."""
    from common.settings import Load
    Load.load_config()


def _check_config() -> dict:
    """Orange tant que rien n'est enregistré ; rouge si le fichier est là mais ne peut pas servir.

    À appeler avant ``load_unit3dbot()``, qui met de côté un fichier abîmé. Ne crée jamais le fichier.
    """
    t0 = time.time()

    def rendre(status, code="", **plus):
        return {"id": "config", "status": status, "code": code, "detail": str(UNIT3DBOT_JSON),
                "ms": _ms(t0), **plus}

    try:
        if not UNIT3DBOT_JSON.exists():
            # Fichier abîmé déjà mis de côté par une autre page : les réglages sont perdus, pas « à faire »
            abime = any(UNIT3DBOT_JSON.parent.glob(UNIT3DBOT_JSON.name + ".corrupt.*.bak"))
            return rendre("error", "illisible") if abime else rendre("warn", "pas_regle")
        if not isinstance(json.loads(UNIT3DBOT_JSON.read_text(encoding="utf-8")), dict):
            return rendre("error", "illisible")
    except (OSError, ValueError):
        return rendre("error", "illisible")
    console = io.StringIO()
    try:
        with contextlib.redirect_stdout(console):
            _essayer_fichier()
    except SystemExit:   # un réglage que le moteur refuse : il en donne le nom, jamais la valeur
        champ = CHAMP_REFUSE.search(console.getvalue())
        return rendre("error", "invalide", champ=champ[1] if champ else "")
    except OSError as exc:   # dossier impossible à créer, par exemple
        return rendre("error", detail=masquer(exc)[:120])
    except Exception:   # valeur d'un autre genre que prévu (un nombre, une liste)
        return rendre("error", "invalide")
    return rendre("ok")


def _check_torrent(u3d: dict) -> dict:
    t0     = time.time()
    tc_cfg = u3d.get("TORRENT_CLIENT_CONFIG", {})
    client = (tc_cfg.get("TORRENT_CLIENT") or "qbittorrent").lower()

    if client == "qbittorrent":
        host   = tc_cfg.get("QBIT_HOST", "")
        port   = tc_cfg.get("QBIT_PORT", 8080)
        user   = tc_cfg.get("QBIT_USER", "admin")
        passwd = tc_cfg.get("QBIT_PASS") or ""
        if not host:
            return {"id": "torrent", "client": client, "status": "warn", "detail": "", "ms": None}
        try:
            import qbittorrentapi
            cl = qbittorrentapi.Client(
                host=host, port=port, username=user, password=passwd,
                VERIFY_WEBUI_CERTIFICATE=False, REQUESTS_ARGS={"timeout": 5},
            )
            cl.auth_log_in()
            ver = str(cl.app_version()).removeprefix("v")  # déjà « v5.3.1 »
            cl.auth_log_out()
            return {"id": "torrent", "client": client,
                    "status": "ok", "detail": f"{host}:{port} — v{ver}", "ms": _ms(t0)}
        except Exception as exc:
            return {"id": "torrent", "client": client,
                    "status": "error", "detail": masquer(exc)[:120], "ms": _ms(t0)}

    if client == "transmission":
        host = tc_cfg.get("TRASM_HOST", "localhost")
        port = int(tc_cfg.get("TRASM_PORT", 9091))
    elif client == "rtorrent":
        host = tc_cfg.get("RTORR_HOST", "localhost")
        port = int(tc_cfg.get("RTORR_PORT", 9091))
    else:
        return {"id": "torrent", "client": client, "status": "warn", "detail": "", "ms": None}

    try:
        s = _socket.create_connection((host, port), timeout=5)
        s.close()
        return {"id": "torrent", "client": client,
                "status": "ok", "detail": f"{host}:{port}", "ms": _ms(t0)}
    except Exception as exc:
        return {"id": "torrent", "client": client,
                "status": "error", "detail": masquer(exc)[:120], "ms": _ms(t0)}


class _SansRedirection(urllib.request.HTTPRedirectHandler):
    """Une clé refusée renvoie parfois à la page de connexion ; et la clé ne suit jamais."""

    def redirect_request(self, *args, **kwargs):
        return None


def _demander_au_tracker(url: str, cle: str) -> tuple[int, str, bytes]:
    """(code HTTP, adresse de renvoi, début de la réponse). Une seule requête, la plus légère."""
    # La clé va dans l'en-tête, jamais dans l'adresse (journaux du serveur)
    req = urllib.request.Request(f"{url}/api/torrents/filter?perPage=1", headers={
        "Accept": "application/json", "User-Agent": "G3MINI-Status/1.0", "Authorization": f"Bearer {cle}"})
    try:
        with urllib.request.build_opener(_SansRedirection).open(req, timeout=8) as r:
            return r.status, "", r.read(200)
    except urllib.error.HTTPError as exc:
        with exc:
            return exc.code, exc.headers.get("Location") or "", b""


def _check_tracker(tr_cfg: dict) -> dict:
    """Rouge seulement si le tracker refuse la clé ; orange si rien n'a pu être vérifié.

    ``code`` : texte de la page (``status.tracker.<code>``) ; ``reglage`` : champ à ouvrir.
    """
    t0  = time.time()
    url = (tr_cfg.get("Gemini_URL") or "").rstrip("/")
    cle = str(tr_cfg.get("Gemini_APIKEY") or "").strip()

    def rendre(status, code="", reglage="", detail=""):
        return {"id": "tracker", "status": status, "code": code, "reglage": reglage,
                "detail": detail, "ms": _ms(t0)}

    if not url:
        return {**rendre("warn", "adresse_absente", "adresse"), "ms": None}
    if cle.lower() in ("", "no_key"):
        return {**rendre("warn", "cle_absente", "cle"), "ms": None}
    if not all("!" <= c <= "~" for c in cle):   # accent, espace, retour à la ligne : rien ne peut partir
        return {**rendre("error", "cle_mal_copiee", "cle_refusee"), "ms": None}
    try:
        code, renvoi, debut = _demander_au_tracker(url, cle)
    except Exception as exc:
        # Avec « utilisateur:motdepasse@ », le texte de l'erreur peut citer le mot de passe
        detail = type(exc).__name__ if "@" in url else masquer(exc)[:120]
        return rendre("warn", "injoignable", "adresse", detail)
    if code == 401 or (300 <= code < 400 and urlsplit(renvoi).path.rstrip("/").endswith("/login")):
        return rendre("error", "cle_refusee", "cle_refusee")
    if code == 200 and debut.lstrip().startswith(b"{"):
        return rendre("ok", detail=masquer(url))
    if code == 429:
        return rendre("warn", "limite")
    if code >= 500:
        return rendre("warn", "panne", detail=f"HTTP {code}")
    # Renvoi ailleurs, page web, adresse inconnue, accès bloqué : on ne sait rien de la clé
    return rendre("warn", "inattendu", "adresse", f"HTTP {code}")


def _check_tmdb(tr_cfg: dict) -> dict:
    t0     = time.time()
    token  = tr_cfg.get("TMDB_ACCESS_TOKEN") or ""
    apikey = tr_cfg.get("TMDB_APIKEY") or ""
    if not token and not apikey:
        return {"id": "tmdb", "status": "warn", "detail": "", "ms": None}
    # Prefer Bearer token (v4) — keeps the key out of the URL and server logs.
    # Fall back to v3 api_key query param only when no token is configured.
    if token and token != "no_key":
        url     = "https://api.themoviedb.org/3/configuration"
        headers = {"Accept": "application/json", "Authorization": f"Bearer {token}"}
    else:
        url     = f"https://api.themoviedb.org/3/configuration?api_key={apikey}"
        headers = {"Accept": "application/json"}
    try:
        req = urllib.request.Request(url, headers=headers)
        with urllib.request.urlopen(req, timeout=8) as r:
            ok = r.status == 200
        return {"id": "tmdb", "status": "ok" if ok else "error",
                "detail": "api.themoviedb.org", "ms": _ms(t0)}
    except urllib.error.HTTPError as exc:
        detail = "Clé API invalide" if exc.code == 401 else f"HTTP {exc.code}"
        return {"id": "tmdb", "status": "error", "detail": detail, "ms": _ms(t0)}
    except Exception as exc:
        return {"id": "tmdb", "status": "error", "detail": masquer(exc)[:120], "ms": _ms(t0)}


_ORDER = ["source", "unit3dup", "config", "torrent", "tracker", "tmdb"]


def get_status_checks(*, force: bool = False) -> list[dict]:
    """Run all checks (parallel) and return sorted results, with 30s TTL cache.

    The lock prevents two simultaneous requests from both launching a full set
    of 6 network checks when the cache is cold or expired.
    """
    with _STATUS_LOCK:
        now = time.time()
        tour = _tour   # avant de lire les réglages : un enregistrement pendant les contrôles les périme
        if not force and _STATUS_CACHE["result"] and _STATUS_CACHE.get("tour") == tour and (now - _STATUS_CACHE["ts"]) < _STATUS_TTL:
            return _STATUS_CACHE["result"]

        config = _check_config()
        try:
            u3d = load_unit3dbot()
        except (OSError, ValueError):   # dit par la carte « Configuration »
            u3d = {}
        web_cfg = load_web_config()
        tr_cfg  = u3d.get("TRACKER_CONFIG", {})

        fns = [
            lambda: _check_source(web_cfg),
            _check_binary,
            lambda: config,
            lambda: _check_torrent(u3d),
            # Sans fichier, l'adresse du tracker est déjà remplie, comme sur la page Config
            lambda: _check_tracker(completer_unit3dbot(u3d)["TRACKER_CONFIG"]),
            lambda: _check_tmdb(tr_cfg),
        ]

        checks: list[dict] = []
        with ThreadPoolExecutor(max_workers=6) as ex:
            futures = {ex.submit(fn): fn for fn in fns}
            for f in as_completed(futures):
                try:
                    checks.append(f.result())
                except Exception as exc:
                    checks.append({"id": "unknown", "status": "error",
                                    "detail": masquer(exc), "ms": 0})

        checks.sort(key=lambda c: _ORDER.index(c["id"]) if c["id"] in _ORDER else 99)
        _STATUS_CACHE["ts"]     = now
        _STATUS_CACHE["result"] = checks
        _STATUS_CACHE["tour"]   = tour
        return checks
