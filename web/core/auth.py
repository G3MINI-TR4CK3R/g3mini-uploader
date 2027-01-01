"""Single-user session authentication."""
import hashlib
import logging
import os
import threading
import time
import uuid

from flask import session, request
from flask.sessions import SecureCookieSessionInterface
from werkzeug.security import generate_password_hash, check_password_hash

from core.conf import (
    ConfigIllisible, lire_web_config_brut, load_web_config, save_mot_de_passe,
)

# Longueur minimale d'un nouveau mot de passe (les anciens restent valables)
MDP_MIN = 10
# Réglage volontaire (environnement) pour ceux qui ont un autre système de connexion
ENV_SANS_MDP = "U3D_AUTH_DISABLED"
# Réglage volontaire : un reverse proxy est devant, ses en-têtes X-Forwarded-* font foi
ENV_PROXY = "U3D_PROXY"
_proxy_signale = False

_creation_lock = threading.Lock()

# ── Server epoch — invalidates all sessions on process restart ───────────────
# A new UUID is generated every time this module is imported (= every start).
# login_user() writes it into the Flask session; _auth_guard checks it.
# Any session created before a restart will have a stale epoch → auto-logout.
_SERVER_EPOCH: str = str(uuid.uuid4())

# ── auth_enabled() TTL cache ─────────────────────────────────────────────────
# auth_enabled() is called by _auth_guard, the Jinja2 context processor and
# api_auth_status() on every request — up to 3 disk reads per request.
# A 5-second TTL cache reduces this to at most one read per 5-second window.
_auth_cache_lock  = threading.Lock()
_auth_cache: dict = {"value": None, "ts": 0.0}
_AUTH_CACHE_TTL   = 5.0   # seconds


# ── Brute-force guard with exponential backoff (#19) ─────────────────────────
# Window grows exponentially after 5 failures: 60 s → 120 s → 240 s → … → 3600 s
# State is in-memory; resets on server restart (acceptable for a local dashboard).
_fail_lock:  threading.Lock = threading.Lock()
_fail_times: dict[str, list[float]] = {}
_fail_count: dict[str, int]         = {}   # consecutive failure count per IP


def derriere_proxy() -> bool:
    return os.environ.get(ENV_PROXY, "").strip().lower() == "true"


def _get_ip() -> str:
    """Adresse du visiteur. Sans ``U3D_PROXY``, X-Forwarded-For est ignoré : le visiteur
    y écrit ce qu'il veut, et changerait d'adresse à chaque essai de mot de passe."""
    global _proxy_signale
    transmis = request.headers.get("X-Forwarded-For", "")
    if transmis and derriere_proxy():
        # La dernière adresse est celle notée par le proxy ; les autres viennent du visiteur
        return transmis.split(",")[-1].strip() or request.remote_addr or "unknown"
    if transmis and not _proxy_signale:
        _proxy_signale = True
        logging.getLogger("core.auth").warning(
            "X-Forwarded-For reçu et ignoré. Derrière un reverse proxy, régler %s=true : sinon "
            "tous les visiteurs comptent comme un seul pour les mots de passe refusés.", ENV_PROXY)
    return request.remote_addr or "unknown"


def _backoff_window(ip: str) -> float:
    """Lockout window in seconds — grows exponentially after 5 failures.

    count ≤ 5  →  60 s  (first strike; 5 attempts allowed)
    count  6   → 120 s  (2×)
    count  7   → 240 s  (4×)
    count  8   → 480 s  (8×)
    …          → max 3600 s (1 h)
    """
    count = _fail_count.get(ip, 0)
    if count <= 5:
        return 60.0
    return min(60.0 * (2 ** (count - 5)), 3600.0)


def is_locked_out() -> bool:
    ip     = _get_ip()
    now    = time.time()
    window = _backoff_window(ip)
    with _fail_lock:
        times = [t for t in _fail_times.get(ip, []) if now - t < window]
        _fail_times[ip] = times
        return len(times) >= 5


def record_failure():
    ip = _get_ip()
    with _fail_lock:
        _fail_times.setdefault(ip, []).append(time.time())
        _fail_count[ip] = _fail_count.get(ip, 0) + 1


def clear_failures():
    ip = _get_ip()
    with _fail_lock:
        _fail_times.pop(ip, None)
        _fail_count.pop(ip, None)


# ── Config helpers ────────────────────────────────────────────────────────────
def auth_enabled() -> bool:
    """Return True when password auth is active.

    Result is cached for 5 seconds (_AUTH_CACHE_TTL) so that the three callers
    per request (_auth_guard, context processor, api_auth_status) share a single
    disk read rather than each loading web_config.json independently.

    The cache is invalidated immediately by save_web_config() via
    invalidate_auth_cache() so toggling auth on/off takes effect instantly.
    """
    now = time.time()
    with _auth_cache_lock:
        if _auth_cache["value"] is not None and (now - _auth_cache["ts"]) < _AUTH_CACHE_TTL:
            return _auth_cache["value"]
    cfg = load_web_config()
    result = bool(cfg.get("auth_enabled")) and bool(cfg.get("auth_password_hash"))
    with _auth_cache_lock:
        _auth_cache["value"] = result
        _auth_cache["ts"]    = now
    return result


def invalidate_auth_cache() -> None:
    """Force next auth_enabled() call to re-read from disk (used by auth routes)."""
    with _auth_cache_lock:
        _auth_cache["value"] = None
        _auth_cache["ts"]    = 0.0

def is_logged_in() -> bool:
    return session.get("u3d_auth") is True

def marque(empreinte: str) -> str:
    """Condensé court de l'empreinte, gardé en session : changer ou effacer le mot de
    passe fait tomber les sessions. Jamais l'empreinte : le cookie est lisible."""
    return hashlib.sha256(empreinte.encode()).hexdigest()[:16] if empreinte else ""

def marque_actuelle() -> str:
    return marque(load_web_config().get("auth_password_hash") or "")

def session_valide() -> bool:
    """Connecté depuis le dernier démarrage, avec le mot de passe en vigueur."""
    return (is_logged_in() and session.get("u3d_epoch") == _SERVER_EPOCH
            and bool(session.get("u3d_mdp")) and session["u3d_mdp"] == marque_actuelle())

class SessionsPerimeesMuettes(SecureCookieSessionInterface):
    """Une requête en retard, partie avec un ancien cookie, ne réécrit pas le nouveau que
    le navigateur vient de recevoir (Flask renouvelle « Se souvenir de moi » à chaque réponse)."""
    def should_set_cookie(self, app, session):
        return session.modified or (super().should_set_cookie(app, session) and session_valide())

def auth_disabled() -> bool:
    return os.environ.get(ENV_SANS_MDP, "").strip().lower() == "true"

def etat_acces() -> str:
    """``illisible`` (réglages abîmés), ``libre`` (réglage d'environnement),
    ``protege`` ou ``a_creer`` (aucun mot de passe : seul l'écran de création répond)."""
    try:
        lire_web_config_brut()
    except ConfigIllisible:
        return "illisible"
    if auth_disabled():
        return "libre"
    return "protege" if auth_enabled() else "a_creer"

def premiere_ouverture() -> bool:
    """Faux après une remise à zéro : elle laisse une empreinte vide dans le fichier."""
    try:
        return "auth_password_hash" not in lire_web_config_brut()
    except ConfigIllisible:
        return True

def acces_ouvert() -> bool:
    etat = etat_acces()
    return etat == "libre" or (etat == "protege" and session_valide())

def creer_mot_de_passe(plain: str) -> str | None:
    """Crée le premier mot de passe et rend son empreinte. ``None`` s'il en existe un."""
    empreinte = hash_password(plain)
    with _creation_lock:
        cfg = lire_web_config_brut()  # sans cache : un seul navigateur l'emporte
        if cfg.get("auth_enabled") and cfg.get("auth_password_hash"):
            return None
        save_mot_de_passe(empreinte)
        invalidate_auth_cache()
    return empreinte

def avertir_reglage_inconnu() -> None:
    """Au démarrage : une valeur mal écrite ne désactive rien, le dire."""
    valeur = os.environ.get(ENV_SANS_MDP, "").strip()
    if valeur and valeur.lower() not in ("true", "false", "0", "no"):
        logging.getLogger("core.auth").warning(
            "%s=%r non reconnu : seul « true » désactive le mot de passe, il reste exigé.",
            ENV_SANS_MDP, valeur)

def hash_password(plain: str) -> str:
    return generate_password_hash(plain, method="pbkdf2:sha256")

def verify_password(plain: str) -> bool:
    cfg = load_web_config()
    h   = cfg.get("auth_password_hash") or ""
    return bool(h) and isinstance(plain, str) and check_password_hash(h, plain)
