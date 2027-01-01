"""Duplicate detection: Gemini API + SQLite TTL cache (C).

4-phase pipeline (called from apply_duplicate_checks):
  Phase 1 — inventory match    : paths in history with source='gemini_inventory'
  Phase 2 — local history match: remaining history paths
  Phase 3 — Gemini name search : existing online check (keyword / title)
  Phase 4 — Gemini TMDB search : online check by TMDB ID for pending items that
             have a tmdb_id; also populates ``gemini_releases`` on every item
             that has a tmdb_id (for the releases column in the scan preview).

Cache storage was previously duplicate_check_cache.json (flat JSON file with a
threading.Lock for read-modify-write safety).  It is now backed by the SQLite
dup_cache table via db_dup_cache_lookup / db_dup_cache_store / db_dup_cache_prune.

Benefits:
  - No more full-file read on every cache hit
  - TTL filtering happens in SQL (WHERE checked_at >= ?) — no Python-side prune
    needed before every lookup
  - _dup_cache_lock removed: SQLite WAL + _DB_LOCK in db.py handle concurrency
  - Periodic prune is now a simple DELETE statement (cheap, O(expired rows))
"""
import os
import logging
import threading
import time
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from functools import lru_cache, partial
from pathlib import Path

from core.fluide import deviner, disque, souffler


class RateLimitError(Exception):
    """Raised when the tracker returns HTTP 429 — propagates out of ThreadPoolExecutor."""

    def __init__(self, message: str = "", retry_after=None):
        super().__init__(message)
        self.retry_after = retry_after


def _retry_after(reponse):
    return getattr(reponse, "headers", {}).get("Retry-After")


class CleRefusee(Exception):
    """Le tracker refuse la clé API (401, 403 ou renvoi à la page de connexion)."""


class RechercheSuspendue(ConnectionError):
    """Analyse arrêtée, ou 429 reçu ailleurs : la seconde recherche n'est pas partie."""


_log = logging.getLogger("core.duplicate")


from core.saisons import regles, titres
from core.secrets_config import sans_identifiants
from core.conf import (
    load_unit3dbot,
    charger_cli,
    load_web_config,
    default_tracker_name,
)
from core.db import (
    db_dup_cache_lookup,
    db_dup_cache_store,
    db_dup_cache_prune,
)


# ── Config helpers ────────────────────────────────────────────────────────────

def _duplicate_skip_threshold_pct() -> float:
    try:
        return float(load_web_config().get("duplicate_ask_pct", 0) or 0)
    except (TypeError, ValueError):
        return 0.0


def _duplicate_cache_ttl_sec() -> int:
    try:
        return max(0, int(load_web_config().get("duplicate_cache_ttl_sec", 0) or 0))
    except (TypeError, ValueError):
        return 0


# ── Marque « non vérifié » ────────────────────────────────────────────────────

def doublons_coupes() -> bool:
    """DUPLICATE_ON=false : choix de l'utilisateur, aucune marque. Lu sans charger la CLI."""
    prefs = load_unit3dbot().get("USER_PREFERENCES") or {}
    return str(prefs.get("DUPLICATE_ON", "")).strip().lower() in {"false", "0", "no"}


def marquer_non_verifie(item: dict, non_verifie: bool) -> None:
    if non_verifie:
        item["dup_non_verifie"] = True
    else:
        item.pop("dup_non_verifie", None)


def marquer_en_attente(items: list) -> None:
    """Aucun contrôle possible : marque tout ce qui attend d'être envoyé."""
    coupes = doublons_coupes()
    for item in items:
        marquer_non_verifie(item, not coupes and item.get("status") == "pending")


# ── Cache key ─────────────────────────────────────────────────────────────────

def _config_hash() -> str:
    """Change avec l'adresse ou la clé du tracker."""
    import hashlib
    try:
        tc  = load_unit3dbot().get("TRACKER_CONFIG", {})
        raw = f"{tc.get('Gemini_URL', '')}:{tc.get('Gemini_APIKEY', '')[:8]}"
        return hashlib.md5(raw.encode()).hexdigest()[:8]
    except Exception:
        return "x"


def _identite(p: Path) -> str:
    """Change dès que le contenu change. La date et la taille d'un dossier ne bougent
    pas quand une vidéo grossit sur place : on y ajoute celles de ses fichiers."""
    try:
        st = p.stat()
        date, taille = st.st_mtime_ns, st.st_size
    except OSError:
        return "missing"
    for racine, _, fichiers in os.walk(p):
        for nom in fichiers:
            try:
                st = os.stat(os.path.join(racine, nom))
            except OSError:
                continue
            date, taille = max(date, st.st_mtime_ns), taille + st.st_size
    return f"{date}:{taille}"


def _resoudre(path_str: str) -> "tuple[Path, bool]":
    p = Path(path_str).resolve()
    return p, p.is_file()


def _dup_cache_key(path_str: str, tracker: str) -> str:
    p, _ = disque(_resoudre, path_str)
    ident = disque(_identite, p)   # parcourt le dossier
    cfg_hash = _config_hash()
    # Sanitize path: on Linux, non-UTF-8 filenames (e.g. Latin-1 encoded "é")
    # become surrogate chars via os.fsdecode().  SQLite rejects surrogates when
    # encoding the query string as UTF-8 → replace them with '?' to avoid the crash.
    safe_p = str(p).encode("utf-8", "replace").decode("utf-8")
    # v5 : à changer avec les règles, pour oublier les verdicts rendus avec les anciennes
    return f"v5|{tracker}|{safe_p}|{ident}|{cfg_hash}"


# ── Recherches réussies, en mémoire ──────────────────────────────────────────
# Après un 429, le contrôle suivant reprend là où le tracker s'est arrêté au
# lieu de tout redemander. Indépendante du cache SQLite, désactivé par défaut.
_MEMOIRE_SEC = 60 * 60
_MEMOIRE_MAX = 50_000
_memoire: OrderedDict = OrderedDict()   # clé → (heure, résultat)
_memoire_lock = threading.Lock()


def _se_souvenir(cle: tuple, resultat) -> None:
    with _memoire_lock:
        _memoire.pop(cle, None)
        _memoire[cle] = (time.monotonic(), resultat)
        while len(_memoire) > _MEMOIRE_MAX:
            _memoire.popitem(last=False)


def _souvenir(cle: tuple):
    """Résultat de moins d'une heure, sinon None."""
    with _memoire_lock:
        trouve = _memoire.get(cle)
    if trouve and time.monotonic() - trouve[0] < _MEMOIRE_SEC:
        return trouve[1]
    return None


def vider_memoire() -> None:
    with _memoire_lock:
        _memoire.clear()


# ── Public cache API (delegates to db_dup_cache_*) ───────────────────────────

def lookup_duplicate_cache(
    path_str: str, tracker: str, skip_th: float, cle: "str | None" = None,
) -> "tuple[bool, dict | None, str | None] | None":
    """Check the SQLite cache for a previous duplicate-check result.

    Returns None on cache miss; (is_dup, info, status) on hit.
    TTL filtering is done in SQL — no Python-side prune needed.
    """
    ttl = _duplicate_cache_ttl_sec()
    if ttl <= 0:
        return None
    key = cle or _dup_cache_key(path_str, tracker)
    return db_dup_cache_lookup(key, skip_th, ttl)


def store_duplicate_cache(
    path_str: str,
    tracker: str,
    skip_th: float,
    is_dup: bool,
    info: "dict | None",
    status: "str | None",
    cle: "str | None" = None,
) -> None:
    """Persist a duplicate-check result to the SQLite cache."""
    ttl = _duplicate_cache_ttl_sec()
    if ttl <= 0:
        return
    key = cle or _dup_cache_key(path_str, tracker)
    safe_path = str(disque(_resoudre, path_str)[0]).encode("utf-8", "replace").decode("utf-8")
    db_dup_cache_store(key, safe_path, tracker, skip_th,
                       is_dup, info, status)


# ── Gemini check ──────────────────────────────────────────────────────────────

@lru_cache(maxsize=20_000)
def _titre_du_tracker(nom: str):
    """Nom d'une release du tracker analysé une seule fois (lecture seule)."""
    from common import title
    return title.Guessit(nom)

def _media_for_scan_path(path_str: str):
    from unit3dup.media import Media
    p, est_fichier = disque(_resoudre, path_str)
    if est_fichier:
        media = Media(folder=str(p.parent), subfolder=p.name)
        media.display_name = p.stem
    else:
        media = Media(folder=str(p), subfolder="")
        media.display_name = p.name
    media.disque = disque
    return media


def _duplicate_deltas_by_id(matches: list[dict]) -> list[dict]:
    by_key: dict[str, dict] = {}
    for m in matches:
        tmdb = m.get("tmdb_id") or 0
        igdb = m.get("igdb_id") or 0
        if tmdb:
            key, label = f"tmdb:{tmdb}", f"TMDB {tmdb}"
        elif igdb:
            key, label = f"igdb:{igdb}", f"IGDB {igdb}"
        else:
            tid = m.get("tracker_id") or "?"
            key, label = f"torrent:{tid}", f"#{tid}"
        prev = by_key.get(key)
        if not prev or m["delta_pct"] < prev["delta_pct"]:
            by_key[key] = {
                "label":     label,
                "delta_pct": m["delta_pct"],
                "name":      m.get("name", ""),
                "size_gb":   m.get("size_gb"),
            }
    return sorted(by_key.values(), key=lambda x: x["delta_pct"])


def _page_par_nom(tracker, mots: str, demande: bool) -> list:
    """Une page de la recherche par nom. Une panne lève toujours une erreur."""
    import requests as _requests

    # Direct request — bypasses Tracker._get()'s 60 s sleep on 429 so we can
    # detect rate-limit immediately and abort the whole batch.
    params = {**tracker.params, "name": mots, "perPage": 100}
    try:
        _r = _requests.get(
            url=tracker.filter_url,
            headers=tracker.headers,
            params=params,
            timeout=10,
        )
        if _r.status_code == 429:
            raise RateLimitError(f"Tracker 429 rate-limit on '{mots}'", _retry_after(_r))
        if demande and (_r.status_code in (401, 403)
                        or str(_r.url).split("?")[0].rstrip("/").endswith("/login")):
            raise CleRefusee()
        _r.raise_for_status()
        resp = _r.json()
    except (RateLimitError, CleRefusee):
        raise
    except Exception as exc:
        # Le message de requests contient l'adresse complète, clé API comprise
        _log.warning("Erreur requête tracker pour '%s' : %s", mots, type(exc).__name__)
        raise ConnectionError(type(exc).__name__) from None

    if not isinstance(resp, dict) or not isinstance(resp.get("data"), list):
        raise ConnectionError("réponse illisible")
    return resp["data"]


def gemini_duplicate_check(path_str: str, tracker_name: str, *,
                           demande: bool = False, passer=None) -> tuple[bool, dict | None]:
    """``demande`` : recherche demandée par l'utilisateur. Elle se fait même si la
    vérification automatique est coupée. Une panne lève toujours une erreur, pour
    ne jamais passer pour « aucun doublon ». ``passer`` (``Rythme.passer``) attend son
    tour avant une seconde recherche, et rend False si l'analyse est arrêtée."""
    import argparse
    charger_cli()
    from common.settings import Load
    from unit3dup import config_settings
    from unit3dup.duplicate import Duplicate
    from common.utility import System
    from unit3dup.release_normalizer import series_folder_name

    Load()
    if not demande and not config_settings.user_preferences.DUPLICATE_ON:
        if passer:   # coupée en pleine analyse : la ligne reste non vérifiée, rien n'est retenu
            raise RechercheSuspendue()
        return False, None

    size_th = config_settings.user_preferences.SIZE_TH
    media   = _media_for_scan_path(path_str)
    cli     = argparse.Namespace(
        duplicate=True, notitle=None, watcher=False,
        noup=False, noseed=False, reseed=False, mt=False,
    )
    # La taille (parcours du dossier) est lue hors de la boucle eventlet
    taille  = disque(System.get_size, media.torrent_path)
    dup     = Duplicate(content=media, tracker_name=tracker_name, cli=cli, taille=taille)
    dup.lecture = deviner
    dup.video = disque(regles().video_locale, media.torrent_path)
    dup.souffler = souffler
    cfg = load_web_config()
    dup.dossier_serie = disque(series_folder_name, media.torrent_path, [
        cfg.get("source_folder"), *(cfg.get("source_folder_bookmarks") or [])])
    skip_th = _duplicate_skip_threshold_pct()
    faites = []

    def page(mots):
        if faites and passer and not passer():
            raise RechercheSuspendue()
        faites.append(mots)
        return _page_par_nom(dup.torrent_info.tracker, mots, demande)

    lignes = dup.chercher(page, skip_th=skip_th, titre=_titre_du_tracker)

    comparaison = regles()
    trouves: list[tuple] = []
    for t_data in lignes:
        souffler()
        juge = dup.juger(t_data, skip_th, titre=_titre_du_tracker)
        if not juge:
            continue
        release, verdict = juge
        attrs = t_data["attributes"]
        trouves.append((comparaison.rang(verdict), {
            "tracker_id": t_data.get("id"),
            "tmdb_id":    attrs.get("tmdb_id") or 0,
            "igdb_id":    attrs.get("igdb_id") or 0,
            "name":       release["name"],
            "size_gb":    release["size_gb"],
            "delta_pct":  verdict.delta,
            "niveau":     verdict.niveau,
            "raison":     verdict.raison,
            "seuil":      verdict.seuil,
        }))

    if not trouves:
        return False, None

    matches = [m for _, m in sorted(trouves, key=lambda t: t[0])]
    best = dict(matches[0])
    best["local_gb"]     = round(dup.fiche().taille or 0, 2)    # content_size peut être en Mo
    best["matches"]      = matches
    best["deltas_by_id"] = _duplicate_deltas_by_id(matches)
    return True, best


# ── Phase 4 helpers ───────────────────────────────────────────────────────────

def _get_local_size_gb(path_str: str) -> float:
    """Compute local content size in GB for a path (file or directory).

    For directories, sums all video file sizes recursively.
    Returns 0.0 on error.
    """
    _VE = {".mkv", ".mp4", ".avi", ".m2ts"}
    p = Path(path_str)
    try:
        if p.is_file():
            return p.stat().st_size / (1024 ** 3)
        elif p.is_dir():
            total = 0
            for f in p.rglob("*"):
                if f.is_file() and f.suffix.lower() in _VE:
                    try:
                        total += f.stat().st_size
                    except OSError:
                        pass
            return total / (1024 ** 3)
    except OSError:
        pass
    return 0.0


def gemini_releases_for_tmdb_id(
    tmdb_id: int,
    tracker_name: str,
) -> list[dict]:
    """Fetch all Gemini releases that match a given TMDB ID.

    Returns a list of release dicts with keys:
      tracker_id, name, resolution, tag, size_gb

    Raises ``RateLimitError`` on HTTP 429 so callers can abort their batch,
    and ``ConnectionError`` when the tracker could not be queried.
    """
    import requests as _requests
    if not tmdb_id:
        return []
    try:
        charger_cli()
        from common.settings import Load
        from unit3dup.torrent import Torrent
        Load()
        t_obj   = Torrent(tracker_name)
        tracker = t_obj.tracker
        params  = {**tracker.params, "tmdbId": str(tmdb_id), "perPage": 100}
        r = _requests.get(
            url=tracker.filter_url,
            headers=tracker.headers,
            params=params,
            timeout=10,
        )
        if r.status_code == 429:
            raise RateLimitError(f"Tracker 429 on tmdb_id={tmdb_id}", _retry_after(r))
        r.raise_for_status()
        resp = r.json()
    except RateLimitError:
        raise
    except Exception as exc:
        _log.warning("gemini_releases_for_tmdb_id(%s): %s", tmdb_id, type(exc).__name__)
        raise ConnectionError(type(exc).__name__) from None

    if not isinstance(resp, dict) or not isinstance(resp.get("data"), list):
        raise ConnectionError("réponse illisible")

    releases: list[dict] = []
    for item_data in resp.get("data", []):
        souffler()
        if regles().lisible(item_data):
            releases.append(regles().release_gemini(
                item_data.get("id"), item_data["attributes"], lecture=deviner))
    return releases


def _statut(info: dict) -> str:
    """Statut de la ligne pour un doublon : le pack qui contient l'épisode l'ignore
    (« pack_incertain » reste à confirmer)."""
    if info.get("raison") == "pack_saison":
        return "skip"
    return "duplicate" if info.get("niveau") == "certain" else "duplicate_ask"


def _juger_collection(resultats: list, total: int, entiere, size_th: float, partis: int = 0) -> tuple:
    """(info, statut) d'une collection : *resultats* sont les films trouvés sur *total*.

    Doublon certain seulement si tous y sont, ou si la collection entière est en ligne
    (sa taille proche : la release d'un seul de ses films ne compte pas). *partis* : films
    déjà envoyés, hors de la ligne ; « N films sur M » les compte comme présents."""
    if entiere and (entiere[0].get("delta_pct", 100) > size_th or entiere[1] == "skip"):
        entiere = None
    if entiere and (entiere[1] == "duplicate" or not resultats):
        return entiere
    if not resultats:
        return None, None
    info = min((r[0] for r in resultats), key=lambda i: i.get("delta_pct", 100))
    certain = len(resultats) == total and all(statut == "duplicate" for _, statut in resultats)
    return ({**info, "raison": "collection", "trouves": len(resultats) + partis, "total": total + partis,
             "niveau": "certain" if certain else "peut_etre",
             "causes": [str(r[0].get("tracker_id") or "") for r in resultats],
             "matches": [m for r in resultats for m in r[0].get("matches") or [r[0]]]},
            "duplicate" if certain else "duplicate_ask")


def _finir(items: list, adresse: str) -> None:
    """Lien vers la release en cause ; « Déjà UP » seulement pour un doublon certain
    (ou le pack qui bloque) à l'utilisateur. Un « Doublon ? » le reste, et dit qu'elle
    est la sienne."""
    try:
        from core.gemini_inventory import get_inventory_list
        miens = {str(t.get("tracker_id")) for t in get_inventory_list() if t.get("tracker_id")}
    except Exception as exc:
        _log.warning("Reclassification inventaire ignorée : %s", exc)
        miens = set()
    for item in items:
        info = item.get("duplicate")
        if not info or item.get("status") not in ("duplicate", "duplicate_ask", "skip"):
            continue
        tid = str(info.get("tracker_id") or "")
        info["url"] = f"{adresse}/torrents/{tid}" if tid and adresse else ""
        info["mienne"] = tid in miens
        if item["status"] == "duplicate_ask":
            continue
        if info.get("raison") == "collection":
            # Toute la collection doit être à l'utilisateur, pas un de ses films
            causes = info.get("causes") or []
            mien = tid if causes and miens.issuperset(causes) else ""
        else:
            surs = [m for m in info.get("matches") or [] if m.get("niveau") == "certain"]
            mien = next((str(c.get("tracker_id")) for c in [info, *surs]
                         if str(c.get("tracker_id") or "") in miens), "")
        if mien:
            item["status"]           = "inventory"
            item["duplicate_source"] = "inventory"
            item["tracker_id"]       = mien
            item["job_id"]           = item.get("job_id") or ""
            item["tracker_url"]      = f"{adresse}/torrents/{mien}" if adresse else ""


def _adresse_gemini() -> str:
    """Pour les liens de la page : sans « utilisateur:motdepasse@ »."""
    try:
        return sans_identifiants(
            load_unit3dbot().get("TRACKER_CONFIG", {}).get("Gemini_URL") or "").rstrip("/")
    except Exception:
        return ""


def _compter(rythme, requete, *args):
    """Une requête au tracker, notée dans *rythme* (réussite, échec ou 429)."""
    try:
        resultat = requete(*args)
    except RateLimitError as exc:
        if rythme:
            rythme.limiter(exc.retry_after)
        raise
    except RechercheSuspendue:
        raise
    except Exception:
        if rythme:
            rythme.echecs += 1
        raise
    if rythme:
        rythme.reussites += 1
    return resultat


def apply_duplicate_checks(
    items: list, *, rythme=None,
) -> tuple[list, bool, list[str]]:
    """Return ``(items, rate_limited, unchecked_paths)``.

    Runs a 4-phase duplicate pipeline:

    Phase 1 — inventory match
        Items whose path appears in history with source='gemini_inventory' are
        marked status='history' with duplicate_source='inventory'.

    Phase 2 — local history match
        Remaining items whose path appears in the rest of history are marked
        status='history' with duplicate_source='local_history'.

    Phase 3 — TMDB ID search + releases enrichment  ← runs FIRST
        Fetches Gemini releases for every item that has a tmdb_id (grouped by
        tmdb_id to avoid redundant API calls).  Stores the list in
        ``item["gemini_releases"]`` for display.  Pending items (collections
        excepted) are judged by ``unit3dup/comparaison.py``, the rules shared with
        the name search and the CLI.

    Phase 4 — Gemini name search  ← fallback for still-pending items
        For items not resolved by Phase 3, queries the tracker API by title.
        Marks matches as 'duplicate' or 'duplicate_ask'.

    *rate_limited* is True when the tracker returned 429 and the batch was
    aborted early.  *unchecked_paths* lists the paths that were not verified.
    *rythme* (``fluide.Rythme``) spaces the requests and keeps count of them.
    """
    tracker = default_tracker_name()
    if not tracker:
        _log.warning(
            "Vérification doublons ignorée : MULTI_TRACKER non configuré dans Unit3Dbot.json "
            "(Paramètres › Tracker › MULTI_TRACKER doit contenir au moins une entrée)"
        )
        marquer_en_attente(items)
        return items, False, []
    try:
        charger_cli()
        from common.settings import Load
        from unit3dup import config_settings
        Load()
        if not config_settings.user_preferences.DUPLICATE_ON:
            _log.warning(
                "Vérification doublons ignorée : DUPLICATE_ON=false dans Unit3Dbot.json "
                "(Paramètres › Préférences › Vérification doublons)"
            )
            for item in items:
                marquer_non_verifie(item, False)
            return items, False, []
        size_th = config_settings.user_preferences.SIZE_TH
    except Exception as exc:
        _log.warning("Vérification doublons ignorée : Load() a échoué — %s", exc)
        marquer_en_attente(items)
        return items, False, []

    # ── Phase 1: Inventory paths (source='gemini_inventory') ─────────────────
    from core.db import db_history_paths_by_source, db_history_paths_set, db_history_info_by_source
    inventory_info  = db_history_info_by_source("gemini_inventory")
    inventory_paths = set(inventory_info.keys())
    _gemini_url = _adresse_gemini()
    for item in items:
        if item.get("status") == "pending" and item.get("path") in inventory_paths:
            info = inventory_info[item["path"]]
            tid  = info.get("tracker_id") or ""
            item.pop("duplicate", None)     # reste d'un contrôle précédent
            item["status"]           = "inventory"
            item["duplicate_source"] = "inventory"
            item["tracker_id"]       = tid
            item["job_id"]           = info.get("job_id") or ""
            item["tracker_url"]      = f"{_gemini_url}/torrents/{tid}" if (tid and _gemini_url) else ""

    # ── Phase 2: All other history paths ─────────────────────────────────────
    hist_paths     = db_history_paths_set()
    non_inv_hist   = hist_paths - inventory_paths
    for item in items:
        if item.get("status") == "pending" and item.get("path") in non_inv_hist:
            item["status"]           = "history"
            item["duplicate_source"] = "local_history"

    skip_th = _duplicate_skip_threshold_pct()

    # ── Phase 3: TMDB ID search + releases enrichment ────────────────────────
    # Runs first — more precise than name search (exact TMDB ID, + resolution
    # and source-type guards prevent WEB/BluRay cross-matches).
    # Also populates gemini_releases on every item with a tmdb_id (for display).
    echecs_tmdb, limite_tmdb = _phase4_enrich_releases(
        items, tracker, size_th, skip_th, pending_only=False, rythme=rythme)

    # ── Phase 4: Gemini name search (fallback for still-pending items) ────────
    # Only runs on items not already resolved by Phase 3.
    pending = [(i, it) for i, it in enumerate(items) if it.get("status") == "pending"]
    if not pending:
        for item in items:
            marquer_non_verifie(item, False)
        _finir(items, _gemini_url)
        return items, limite_tmdb, []

    # Prune expired cache entries opportunistically (once per batch, not per item)
    ttl = _duplicate_cache_ttl_sec()
    if ttl > 0:
        pruned = db_dup_cache_prune(ttl)
        if pruned:
            _log.debug("Cache doublons : %d entrée(s) expirée(s) supprimée(s)", pruned)

    # Shared abort flag: set by the first thread that hits a 429.
    # Dans une analyse suivie, un 429 de la recherche TMDB arrête aussi celle par nom
    abort_flag = [bool(rythme and limite_tmdb)]

    def _run_single_check(path: str) -> "tuple[bool, dict | None, str | None] | None":
        """Check one path (file or folder). Returns (is_dup, info, status),
        or None if the batch is aborted and nothing is known about this path."""
        cle_cache = _dup_cache_key(path, tracker)
        cached = lookup_duplicate_cache(path, tracker, skip_th, cle=cle_cache)
        if cached is not None:
            return cached
        cle = ("nom", cle_cache, size_th)
        trouve = _souvenir(cle)
        if trouve is None:
            if rythme and not abort_flag[0] and not rythme.passer():
                return None     # « Arrêter » : la ligne reste non vérifiée
            if abort_flag[0]:   # posé, au besoin, pendant qu'on attendait son tour
                return None
            try:
                trouve = _compter(rythme, partial(
                    gemini_duplicate_check, passer=lambda: not abort_flag[0] and rythme.passer(),
                ) if rythme else gemini_duplicate_check, path, tracker)
            except RechercheSuspendue:
                return None
            _se_souvenir(cle, trouve)
        is_dup, info = trouve
        status = _statut(info) if is_dup and info else None
        store_duplicate_cache(path, tracker, skip_th, bool(is_dup and info), info, status,
                              cle=cle_cache)
        return is_dup, info, status

    def _check(entry):
        """Rend (info, status, en_erreur, sauté). Une erreur n'est jamais mise en cache."""
        _idx, it = entry
        files = (it.get("files") or []) if it.get("type") == "collection" else []
        trouves, entiere, en_erreur = [], None, False
        # Collection : chaque film, puis le dossier, au cas où elle serait en ligne entière
        for path in [*files, it["path"]]:
            try:
                resultat = _run_single_check(path)
                if resultat is None:
                    return None, None, False, True
                is_dup, info, status = resultat
            except RateLimitError:
                abort_flag[0] = True
                raise
            except Exception as exc:
                _log.warning("Vérification doublons en échec : %s", type(exc).__name__)
                en_erreur = True
                continue
            if is_dup and info and status:
                if path == it["path"]:
                    entiere = (info, status)
                else:
                    trouves.append((info, status))
        if it.get("type") == "collection":    # sans film : le dossier seul (envoi automatique)
            info, status = _juger_collection(trouves, len(files), entiere, size_th,
                                             len(it.get("films_partis") or []))
        else:
            info, status = entiere or (None, None)
        return info, status, en_erreur, False

    rate_limited    = limite_tmdb
    checked_indices: set[int] = set()
    non_verifies    = set(echecs_tmdb)

    with ThreadPoolExecutor(max_workers=3) as ex:
        futures = {ex.submit(_check, entry): entry for entry in pending}
        for fut in as_completed(futures):
            idx = futures[fut][0]
            try:
                info, status, en_erreur, saute = fut.result()
            except RateLimitError:
                rate_limited = True
                non_verifies.add(idx)
                _log.warning("Vérification doublons interrompue : rate-limit 429 du tracker")
                continue

            if saute:
                non_verifies.add(idx)
                continue
            checked_indices.add(idx)
            if en_erreur:
                non_verifies.add(idx)
            if not info or not status:
                continue
            items[idx]["status"]           = status
            items[idx]["duplicate"]        = info
            items[idx]["duplicate_source"] = "season_pack" if status == "skip" else "name_search"

    unchecked_paths = [
        it["path"] for i, it in pending
        if it.get("status") == "pending" and (i not in checked_indices or i in echecs_tmdb)
    ] if rate_limited else []

    for i, item in enumerate(items):
        marquer_non_verifie(item, item.get("status") == "pending" and i in non_verifies)

    _finir(items, _gemini_url)

    return items, rate_limited, unchecked_paths


def _phase4_enrich_releases(
    items: list,
    tracker_name: str,
    size_th: float,
    skip_th: float,
    *,
    pending_only: bool,
    rythme=None,
) -> "tuple[set[int], bool]":
    """Phase 4: fetch Gemini releases by TMDB ID for all items that have one.

    Populates ``item["gemini_releases"]`` for the scan preview releases column.
    For items whose status is still 'pending', additionally checks size delta
    and may upgrade to 'duplicate' / 'duplicate_ask' (with duplicate_source
    set to 'tmdb_id').

    Groups unique tmdb_ids to avoid redundant API calls.
    Rate-limit errors abort the Phase 4 batch gracefully (Phase 3 results
    are preserved).

    Returns the indices of the items whose TMDB search failed, and whether the
    tracker answered 429.
    """
    # Collect unique tmdb_ids
    tmdb_id_to_indices: dict[int, list[int]] = {}
    for i, item in enumerate(items):
        tid = item.get("tmdb_id") or 0
        if tid > 0:
            tmdb_id_to_indices.setdefault(tid, []).append(i)

    if not tmdb_id_to_indices:
        return set(), False

    # Fetch releases in parallel (one request per unique tmdb_id)
    releases_by_tmdb: dict[int, list[dict]] = {}
    phase4_abort = [False]

    def _fetch(tmdb_id: int) -> "tuple[int, list[dict] | None]":
        """``None`` : la recherche n'a pas abouti."""
        cle = ("tmdb", tracker_name, tmdb_id, _config_hash())
        releases = _souvenir(cle)
        if releases is not None:
            return tmdb_id, releases
        if rythme and not phase4_abort[0] and not rythme.passer():
            return tmdb_id, None
        if phase4_abort[0]:
            return tmdb_id, None
        try:
            releases = _compter(rythme, gemini_releases_for_tmdb_id, tmdb_id, tracker_name)
            _se_souvenir(cle, releases)
            return tmdb_id, releases
        except RateLimitError:
            phase4_abort[0] = True
            _log.warning("Phase 4 doublons : rate-limit 429 — enrichissement TMDB interrompu")
            return tmdb_id, None
        except Exception as exc:
            _log.debug("Phase 4 fetch tmdb_id=%s: %s", tmdb_id, type(exc).__name__)
            return tmdb_id, None

    with ThreadPoolExecutor(max_workers=3) as ex:
        fmap = {ex.submit(_fetch, tid): tid for tid in tmdb_id_to_indices}
        for fut in as_completed(fmap):
            try:
                tmdb_id, releases = fut.result()
                releases_by_tmdb[tmdb_id] = releases
            except Exception:
                pass

    echecs = {i for tid, indices in tmdb_id_to_indices.items()
              if releases_by_tmdb.get(tid) is None for i in indices}

    # Assign releases + run size-based duplicate detection for pending items
    for i, item in enumerate(items):
        tid = item.get("tmdb_id") or 0
        if not tid:
            continue
        releases = releases_by_tmdb.get(tid) or []
        item["gemini_releases"] = releases

        item_type = item.get("type", "")
        # Une collection ne se juge que film par film : ce numéro TMDB n'en désigne qu'un
        if item.get("status") != "pending" or not releases or item_type == "collection":
            continue

        comparaison = regles()
        local_gb = disque(_get_local_size_gb, item["path"])
        saison, episode = item.get("season_num"), item.get("episode_num")
        genre = ("serie" if item_type in ("season", "integrale")
                 else "film" if item_type == "file" else "")
        locale = comparaison.fiche(
            item.get("name") or "", genre=genre, saison=saison, episode=episode,
            resolution=item.get("resolution"), source=item.get("source_type"),
            codec=item.get("encoding"), taille=local_gb,
            integrale=item_type == "integrale", lecture=deviner,
            video=disque(comparaison.video_locale, item["path"]) if item_type == "file" else None)

        titre = titres().lire(item.get("name") or "", locale.genre, deviner)
        trouves = []
        for rel in releases:
            souffler()
            verdict = comparaison.comparer(
                locale, comparaison.fiche_release(rel, lecture=deviner), size_th, skip_th)
            # « Partie 1 » et « Partie 2 » sous le même numéro TMDB, sauf même nom ou même fichier
            if verdict.niveau == "non" or verdict.raison not in ("meme_nom", "meme_fichier") and (
                    titres().numeros_opposes(titre, titres().lire(rel.get("name") or "", locale.genre, deviner))):
                continue
            # Sans taille, seul un pack qui contient l'épisode compte
            if verdict.raison not in ("pack_saison", "pack_incertain", "meme_fichier") and not (
                    local_gb > 0 and rel.get("size_gb", 0) > 0):
                continue
            trouves.append((comparaison.rang(verdict), verdict,
                            {**rel, "delta_pct": verdict.delta, "niveau": verdict.niveau}))
        if not trouves:
            continue

        trouves.sort(key=lambda t: t[0])
        _, verdict, best = trouves[0]
        item["status"] = _statut({"niveau": verdict.niveau, "raison": verdict.raison})
        item["duplicate_source"] = "season_pack" if item["status"] == "skip" else "tmdb_id"
        item["duplicate"] = {
            "tracker_id":  best.get("tracker_id", ""),
            "name":        best.get("name", ""),
            "size_gb":     best.get("size_gb", 0),
            "delta_pct":   verdict.delta,
            "local_gb":    round(local_gb, 2),
            "seuil":       verdict.seuil,
            "niveau":      verdict.niveau,
            "raison":      verdict.raison,
            "par":         "tmdb",     # à rejuger si le numéro TMDB change
            "matches":     [t[2] for t in trouves],
            "deltas_by_id": [],
        }

    return echecs, phase4_abort[0]


# ── Public Phase-4-only entry point ──────────────────────────────────────────

def _marquer_partiel(items: list, indices) -> None:
    """Contrôle partiel : il pose la marque, il ne la retire jamais."""
    if doublons_coupes():
        return
    for i in indices:
        if items[i].get("status") == "pending":
            marquer_non_verifie(items[i], True)


def apply_phase4_checks(items: list) -> list:
    """Run only Phase 4 (TMDB-ID duplicate detection + releases enrichment).

    Called by /api/scan/recheck-tmdb-dup when the user updates a TMDB ID and
    wants to refresh duplicate detection without re-running the full pipeline.

    Stale Phase 4 results (duplicate_source='tmdb_id') are reset to 'pending'
    and gemini_releases is cleared before re-running so the slate is clean.
    """
    tracker = default_tracker_name()
    if not tracker:
        _log.warning("apply_phase4_checks: MULTI_TRACKER non configuré — ignoré")
        _marquer_partiel(items, range(len(items)))
        return items
    try:
        charger_cli()
        from common.settings import Load
        from unit3dup import config_settings
        Load()
        if not config_settings.user_preferences.DUPLICATE_ON:
            return items
        size_th = config_settings.user_preferences.SIZE_TH
    except Exception as exc:
        _log.warning("apply_phase4_checks: Load() a échoué — %s", exc)
        _marquer_partiel(items, range(len(items)))
        return items

    skip_th = _duplicate_skip_threshold_pct()

    # Reset stale Phase 4 results so they are re-evaluated with the new TMDB ID.
    remis = set()   # anciens doublons : la recherche par nom ne les a jamais vus
    for i, item in enumerate(items):
        par_tmdb = (item.get("duplicate") or {}).get("par") == "tmdb"
        if ((par_tmdb and item.get("status") in ("duplicate", "duplicate_ask", "skip", "inventory"))
                or (item.get("duplicate_source") == "tmdb_id"
                    and item.get("status") in ("duplicate", "duplicate_ask"))):
            item["status"] = "pending"
            remis.add(i)
            for cle in ("duplicate", "duplicate_source", "tracker_id", "tracker_url"):
                item.pop(cle, None)
        item.pop("gemini_releases", None)  # always clear — will be repopulated

    echecs, _ = _phase4_enrich_releases(items, tracker, size_th, skip_th, pending_only=False)
    _marquer_partiel(items, echecs | remis)
    _finir(items, _adresse_gemini())
    return items
