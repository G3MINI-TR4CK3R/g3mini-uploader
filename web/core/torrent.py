"""qBittorrent client: torrent list with state labels."""
import logging
import re
import threading
import time
from urllib.parse import urlparse

from core.conf import _module_cli, load_unit3dbot, _human, masquer

_log = logging.getLogger("core.torrent")

# 15-second in-process cache — avoids a qBit round-trip on every /api/history page load
_QBIT_CACHE: dict = {"ts": 0.0, "data": None, "err": None, "tour": 0}
_qbit_tour = 0   # avance à chaque enregistrement des réglages
_QBIT_TTL   = 15.0
_QBIT_LOCK  = threading.Lock()

_QBIT_STATE = {
    "uploading":          ("Partage",         "success"),
    "stalledUP":          ("Partage",         "success"),
    "forcedUP":           ("Partage forcé",   "success"),
    "queuedUP":           ("File (seed)",     "secondary"),
    "checkingUP":         ("Vérification",    "warning"),
    "checkingDL":         ("Vérification",    "warning"),
    "checkingResumeData": ("Vérification",    "warning"),
    "downloading":        ("Téléchargement",  "info"),
    "stalledDL":          ("En attente",      "secondary"),
    "queuedDL":           ("File (DL)",       "secondary"),
    "pausedUP":           ("Pause ↑",         "secondary"),
    "pausedDL":           ("Pause ↓",         "secondary"),
    "stoppedUP":          ("Stoppé ↑",        "secondary"),
    "stoppedDL":          ("Stoppé ↓",        "secondary"),
    "error":              ("Erreur",          "danger"),
    "missingFiles":       ("Fichiers manq.",  "danger"),
    "moving":             ("Déplacement",     "info"),
}


def get_qbit_torrents(*, force: bool = False) -> tuple[list, str | None]:
    """Return the cached torrent list, refreshing at most every _QBIT_TTL seconds.

    Pass ``force=True`` from the Stats page (live view) to bypass the cache.
    """
    with _QBIT_LOCK:
        now = time.time()
        tour = _qbit_tour
        if not force and _QBIT_CACHE["data"] is not None and _QBIT_CACHE["tour"] == tour and (now - _QBIT_CACHE["ts"]) < _QBIT_TTL:
            return _QBIT_CACHE["data"], _QBIT_CACHE["err"]

        result, err = _fetch_qbit_torrents()
        _QBIT_CACHE["data"] = result
        _QBIT_CACHE["err"]  = err
        _QBIT_CACHE["ts"]   = now
        _QBIT_CACHE["tour"] = tour
        return result, err


def oublier() -> None:
    """Réglages changés : relire le client torrent."""
    global _qbit_tour
    _qbit_tour += 1
    invalider_etats_gemini()


# ── Gemini : état dans le client, par numéro de torrent ───────────────────────

_SEEDING_CACHE: dict = {"ts": 0.0, "data": None, "err": None, "url": "", "tour": 0}
_SEEDING_TTL   = 60.0
_SEEDING_LOCK  = threading.Lock()
_LECTURE_LOCK  = threading.Lock()   # une seule lecture complète à la fois
_COMMENT_ID_RE = re.compile(r"/torrents/(\d+)")
# hash → numéro Gemini ("" : pas un torrent Gemini). Le commentaire ne change pas.
_ID_PAR_HASH: dict = {}
_ATTENTE_MAX = 1.5   # secondes
_ECHECS_MAX = 3      # lectures en échec avant de renoncer aux torrents suivants
_lecture: "threading.Event | None" = None   # levé quand la lecture en fond est finie
_ID_HOTE = ""   # le site pour lequel ces numéros ont été lus
# Du plus favorable au moins favorable : plusieurs torrents peuvent porter un numéro.
_ETATS = ("en_seed", "verification", "telechargement", "deplacement", "arrete",
          "fichiers_manquants", "erreur")


def _etat(state: str) -> str:
    if state in ("uploading", "stalledUP", "forcedUP", "queuedUP"):
        return "en_seed"
    if state.startswith(("paused", "stopped")):
        return "arrete"
    if state.startswith("checking"):
        return "verification"
    return {"error": "erreur", "missingFiles": "fichiers_manquants",
            "moving": "deplacement"}.get(state, "telechargement")


def invalider_etats_gemini() -> None:
    with _SEEDING_LOCK:
        _SEEDING_CACHE["data"] = None
        _SEEDING_CACHE["tour"] += 1


def get_qbit_gemini_etats(gemini_url: str) -> tuple[dict[str, str], str | None]:
    """({numéro Gemini: état}, erreur) pour les torrents Gemini présents dans qBittorrent.

    Erreur : « url », « client_autre » (pas qBittorrent) ou « injoignable » (lecture
    incomplète : une absence ne prouve rien). Gardé 60 secondes.
    """
    with _LECTURE_LOCK:
        with _SEEDING_LOCK:
            cache = _SEEDING_CACHE
            if (cache["data"] is not None and cache["url"] == gemini_url
                    and time.time() - cache["ts"] < _SEEDING_TTL):
                return cache["data"], cache["err"]
            tour = cache["tour"]
        result, err = _fetch_gemini_etats(gemini_url)
        with _SEEDING_LOCK:
            if tour == _SEEDING_CACHE["tour"]:  # pas invalidé pendant la lecture
                _SEEDING_CACHE.update(ts=time.time(), data=result, err=err, url=gemini_url)
        return result, err


def _lire_en_fond(gemini_url: str) -> None:
    """Lit les commentaires pas encore connus, sans faire attendre la page plus de
    ``_ATTENTE_MAX`` : un ancien qBittorrent les donne un par un."""
    global _lecture
    with _SEEDING_LOCK:
        if _lecture is None or _lecture.is_set():
            fini = _lecture = threading.Event()

            def lire():
                try:
                    get_qbit_gemini_etats(gemini_url)
                finally:
                    fini.set()

            threading.Thread(target=lire, daemon=True, name="NumerosGemini").start()
        fini = _lecture
    # Pas ``Thread.join(délai)`` : sous eventlet et Python 3.13, il lève au bout du délai.
    fini.wait(_ATTENTE_MAX)


def torrents_par_numero_gemini(torrents: list, gemini_url: str) -> dict[str, dict]:
    """{numéro Gemini: torrent} parmi ceux de ``get_qbit_torrents``.

    Plusieurs torrents sous un même numéro : le plus favorable. Une lecture encore en
    cours complète les affichages suivants.
    """
    if not gemini_url:
        return {}
    _lire_en_fond(gemini_url)
    numeros = _ID_PAR_HASH.copy()  # sans verrou : la lecture peut le tenir longtemps
    rang = lambda t: _ETATS.index(_etat(t["state"]))
    par_numero: dict[str, dict] = {}
    for torrent in sorted(torrents, key=rang, reverse=True):
        numero = numeros.get(torrent["hash"])
        if numero:
            par_numero[numero] = torrent
    return par_numero


def _numero_gemini(cl, torrent, hote: str) -> str:
    """Numéro lu dans le commentaire d'un torrent annoncé chez Gemini, sinon ""."""
    commentaire = torrent.get("comment")
    if commentaire is None:  # anciens qBittorrent : pas dans la liste
        annonce = hote in (torrent.get("tracker") or "").lower()
        if not annonce and not _annonce_chez(cl, torrent.hash, hote):
            return ""
        commentaire = cl.torrents_properties(torrent_hash=torrent.hash).get("comment")
    numeros = _COMMENT_ID_RE.findall(commentaire or "")
    if not numeros:
        return ""
    if (hote in commentaire.lower() or hote in (torrent.get("tracker") or "").lower()
            or _annonce_chez(cl, torrent.hash, hote)):
        return numeros[-1]  # un préfixe peut précéder l'URL
    return ""


def _annonce_chez(cl, info_hash: str, hote: str) -> bool:
    # Le champ ``tracker`` est souvent vide à l'arrêt : tous les trackers configurés
    return any(hote in (tr.get("url") or "").lower()
               for tr in cl.torrents_trackers(torrent_hash=info_hash) or [])


def _fetch_gemini_etats(gemini_url: str) -> tuple[dict[str, str], str | None]:
    if not gemini_url:
        return {}, "url"

    cfg = load_unit3dbot().get("TORRENT_CLIENT_CONFIG", {})
    if (cfg.get("TORRENT_CLIENT") or "").lower() != "qbittorrent":
        return {}, "client_autre"

    global _ID_HOTE
    hote = urlparse(gemini_url).netloc.lower()
    if hote != _ID_HOTE:
        _ID_PAR_HASH.clear()
        _ID_HOTE = hote
    try:
        import qbittorrentapi
        cl = qbittorrentapi.Client(
            host=cfg.get("QBIT_HOST", "http://localhost"), port=cfg.get("QBIT_PORT", 8080),
            username=cfg.get("QBIT_USER", "admin"), password=cfg.get("QBIT_PASS") or "",
            VERIFY_WEBUI_CERTIFICATE=False, REQUESTS_ARGS={"timeout": 5},
        )
        cl.auth_log_in()
        etats: dict[str, str] = {}
        presents, erreur, echecs = set(), None, 0
        for torrent in cl.torrents_info():
            h = torrent.hash
            presents.add(h)
            numero = _ID_PAR_HASH.get(h)
            if numero is None:
                if echecs >= _ECHECS_MAX:
                    continue
                try:
                    numero = _numero_gemini(cl, torrent, hote)
                except qbittorrentapi.NotFound404Error:
                    continue  # retiré pendant la lecture
                except Exception:
                    erreur = "injoignable"  # rien n'est gardé : relu la prochaine fois
                    echecs += 1
                    continue
                if torrent.state not in ("metaDL", "forcedMetaDL"):  # commentaire pas encore là
                    _ID_PAR_HASH[h] = numero
            if numero:
                etat = _etat(torrent.state)
                etats[numero] = min(etat, etats.get(numero, etat), key=_ETATS.index)
        for h in set(_ID_PAR_HASH) - presents:
            del _ID_PAR_HASH[h]
        cl.auth_log_out()
        return etats, erreur
    except Exception as exc:
        # Le texte de l'exception peut porter l'adresse et les identifiants
        _log.warning("Lecture de qBittorrent impossible : %s", type(exc).__name__)
        return {}, "injoignable"


def noms_incomplets() -> set:
    """Noms des torrents que qBittorrent n'a pas fini de télécharger ; vide sans réponse :
    un client absent n'empêche pas l'envoi automatique."""
    cfg = load_unit3dbot().get("TORRENT_CLIENT_CONFIG", {})
    if (cfg.get("TORRENT_CLIENT") or "").lower() != "qbittorrent":
        return set()
    try:
        import qbittorrentapi
        cl = qbittorrentapi.Client(
            host=cfg.get("QBIT_HOST", "http://localhost"), port=cfg.get("QBIT_PORT", 8080),
            username=cfg.get("QBIT_USER", "admin"), password=cfg.get("QBIT_PASS") or "",
            VERIFY_WEBUI_CERTIFICATE=False, REQUESTS_ARGS={"timeout": 5},
        )
        cl.auth_log_in()
        noms = _module_cli("stabilite").noms_incomplets(cl.torrents_info())
        cl.auth_log_out()
        return noms
    except Exception as exc:
        _log.debug("Téléchargements de qBittorrent illisibles : %s", type(exc).__name__)
        return set()


def _fetch_qbit_torrents() -> tuple[list, str | None]:
    u3d = load_unit3dbot()
    cfg = u3d.get("TORRENT_CLIENT_CONFIG", {})
    if (cfg.get("TORRENT_CLIENT") or "").lower() != "qbittorrent":
        return [], "Client non configuré sur qBittorrent"
    host   = cfg.get("QBIT_HOST", "http://localhost")
    port   = cfg.get("QBIT_PORT", 8080)
    user   = cfg.get("QBIT_USER", "admin")
    passwd = cfg.get("QBIT_PASS") or ""
    try:
        import qbittorrentapi
        cl = qbittorrentapi.Client(
            host=host, port=port, username=user, password=passwd,
            VERIFY_WEBUI_CERTIFICATE=False, REQUESTS_ARGS={"timeout": 5},
        )
        cl.auth_log_in()
        out = []
        for t in cl.torrents_info():
            label, cls = _QBIT_STATE.get(t.state, (t.state, "secondary"))
            out.append({
                "name":                 t.name,
                "hash":                 t.hash,
                "size":                 t.size,
                "size_human":           _human(t.size),
                "ratio":                round(t.ratio, 2),
                "state":                t.state,
                "state_label":          label,
                "state_class":          cls,
                "upload_speed":         t.upspeed,
                "upload_speed_human":   _human(t.upspeed) + "/s",
                "download_speed":       t.dlspeed,
                "download_speed_human": _human(t.dlspeed) + "/s",
                "uploaded":             t.uploaded,
                "uploaded_human":       _human(t.uploaded),
                "progress":             round(t.progress * 100, 1),
                "added_on":             t.added_on,
                "category":             t.category,
                "seeding_time":         t.get("seeding_time", 0) or 0,
                "num_complete":         t.get("num_complete", 0) or 0,
            })
        cl.auth_log_out()
        return out, None
    except Exception as exc:
        return [], masquer(exc)
