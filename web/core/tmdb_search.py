"""Lightweight TMDB ID search for scan items.

Does NOT use the full CLI stack (no DbOnline, no diskcache, no Media object).
Uses requests directly with credentials from load_unit3dbot().

Public API
----------
search_tmdb_item(name, item_type)
    -> {"tmdb_id": int, "tmdb_title": str, "tmdb_year": str|None} | None
    Returns None on error or no match.

enrich_items_with_tmdb(items)
    -> same list with tmdb_id / tmdb_title added to pending items that lack one.
"""
import logging
import re
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

import requests

from core.conf import load_unit3dbot
from core.fluide import deviner
from core import saisons

_log = logging.getLogger("core.tmdb_search")

_TMDB_BASE = "https://api.themoviedb.org/3"

# Items whose type maps to TV search
_TV_TYPES = {"integrale", "season"}

# TMDB genre ID for documentary content (same for movies and TV shows)
_TMDB_GENRE_DOCUMENTARY = 99

# In-process cache for English titles — avoids redundant TMDB calls within a session
_en_title_cache: dict[tuple, str | None] = {}

# Cache (tmdb_id, abs_ep) → (season_num, ep_in_season)
_season_ep_cache: dict[tuple, tuple] = {}


def oublier() -> None:
    """Réglages changés : un échec dû à l'ancienne clé ne doit pas rester en mémoire."""
    _en_title_cache.clear()
    _season_ep_cache.clear()

# Detect episode files by name (SxxExx pattern)
_EPISODE_NAME_RE = re.compile(r'\bS\d{1,2}E\d{1,4}\b', re.IGNORECASE)


def _item_search_type(item: dict) -> str:
    """Return the TMDB search category for an item ('season'=TV or the raw type).

    TMDB has separate numeric ID spaces for movies and TV shows.
    A 'file' item that is an episode (SxxExx name or episode_num present)
    must use the TV endpoint — not the movie endpoint — to avoid hitting a
    completely different title that happens to share the same integer ID.
    """
    t = item.get("type", "file")
    if t in _TV_TYPES:
        return t
    if t == "file":
        if item.get("episode_num") is not None or item.get("season_num") is not None:
            return "season"
        if _EPISODE_NAME_RE.search(item.get("name", "")):
            return "season"
    return t


def _extract_origin(data: dict) -> str:
    """Extract a comma-joined ISO-3166-1 country string from a TMDB result dict.

    Handles both search results (origin_country: ["FR", "US"]) and detail
    endpoints (production_countries: [{"iso_3166_1": "US", ...}]).
    """
    codes = data.get("origin_country")
    if codes and isinstance(codes, list):
        return ", ".join(str(c) for c in codes if c)
    countries = data.get("production_countries")
    if countries and isinstance(countries, list):
        return ", ".join(
            str(c.get("iso_3166_1") or "")
            for c in countries
            if c.get("iso_3166_1")
        )
    return ""


# ── Credentials ───────────────────────────────────────────────────────────────

def _tmdb_auth() -> tuple[dict, dict]:
    """Return (headers, params) for TMDB auth from Unit3Dbot.json.

    Priority:
      1. TMDB_ACCESS_TOKEN → Authorization: Bearer (v3/v4 recommended)
      2. TMDB_APIKEY        → api_key query param (legacy)
    Returns ({}, {}) when no credentials are configured.
    """
    tc = load_unit3dbot().get("TRACKER_CONFIG", {})
    token = tc.get("TMDB_ACCESS_TOKEN", "") or ""
    if isinstance(token, str) and token.strip().lower() not in {"", "no_key"}:
        return {"Authorization": f"Bearer {token.strip()}"}, {}
    key = tc.get("TMDB_APIKEY", "") or ""
    if isinstance(key, str) and key.strip().lower() not in {"", "no_key"}:
        return {}, {"api_key": key.strip()}
    return {}, {}


# ── Name parsing ──────────────────────────────────────────────────────────────

def _parse_title_year(name: str) -> tuple[str, int | None]:
    """Use guessit to extract (title, year) from a release name.

    Falls back to a simple strip of resolution/codec markers.
    """
    try:
        g = deviner(name)
        title = str(g.get("title") or "").strip() or name
        year  = g.get("year")
        return title, (int(year) if year else None)
    except Exception:
        # Minimal fallback: strip common release junk
        clean = re.sub(
            r"[\._\-]?(4K|UHD|FRENCH|MULTI|VOSTFR|BluRay|BDRip|WEB[\.\-]?DL"
            r"|HDTV|x264|x265|H\.?264|H\.?265|HEVC|AAC|DTS|AC3|10bit|HDR"
            r"|REMUX|PROPER|REPACK).*$",
            "", name, flags=re.I,
        ).strip(" .-_")
        # Extract year if present
        m = re.search(r"\b(19|20)\d{2}\b", clean)
        year = int(m.group(0)) if m else None
        if year:
            clean = clean[:m.start()].strip(" .-_")
        return clean or name, year


# ── TMDB HTTP search ──────────────────────────────────────────────────────────

def _demander(endpoint: str, headers: dict, params: dict, rythme) -> "requests.Response":
    """GET TMDB à l'allure de l'analyse, qui note un 429."""
    if rythme and not rythme.passer():
        raise InterruptedError("analyse arrêtée")
    r = requests.get(endpoint, headers=headers, params=params, timeout=8)
    if rythme:
        if r.status_code == 429:
            rythme.limiter(r.headers.get("Retry-After"))
        else:
            rythme.reussites += 1
    return r


def _tmdb_search(title: str, year: int | None, category: str, rythme=None) -> dict | None:
    """Direct TMDB API search. Returns first matching result dict or None."""
    headers, auth_params = _tmdb_auth()
    if not headers and not auth_params:
        return None  # no credentials

    endpoint = f"{_TMDB_BASE}/search/{'tv' if category == 'tv' else 'movie'}"
    params = {**auth_params, "query": title, "language": "fr-FR"}
    if year:
        year_key = "first_air_date_year" if category == "tv" else "primary_release_year"
        params[year_key] = year

    try:
        r = _demander(endpoint, headers, params, rythme)
        if r.status_code == 401:
            _log.warning("TMDB auth failed (401) — vérifier TMDB_APIKEY / TMDB_ACCESS_TOKEN")
            return None
        r.raise_for_status()
        results = r.json().get("results") or []
        if not results:
            # retry without year constraint if we had one
            if year:
                params.pop("primary_release_year", None)
                params.pop("first_air_date_year", None)
                r2 = _demander(endpoint, headers, params, rythme)
                r2.raise_for_status()
                results = r2.json().get("results") or []
        if not results:
            return None
        hit = results[0]
        hit_title = hit.get("title") or hit.get("name") or ""
        hit_date  = hit.get("release_date") or hit.get("first_air_date") or ""
        hit_year  = hit_date[:4] if hit_date else None
        return {
            "tmdb_id":     int(hit.get("id") or 0),
            "tmdb_title":  hit_title,
            "tmdb_year":   hit_year,
            "tmdb_origin": _extract_origin(hit),
            "genre_ids":   [int(g) for g in (hit.get("genre_ids") or []) if g],
        }
    except Exception as exc:
        _log.debug("TMDB search error for '%s': %s", title, exc)
        return None


def _fiche_retenue(genre: str, numero: int, rythme=None) -> "dict | None":
    """La fiche d'un numéro retenu ; TMDB en panne : le numéro seul. ``None`` après un 429."""
    trouve = {"tmdb_id": numero, "tmdb_retenu": True}
    headers, auth_params = _tmdb_auth()
    try:
        r = _demander(f"{_TMDB_BASE}/{genre}/{numero}", headers,
                      {**auth_params, "language": "fr-FR"}, rythme)
        if r.status_code == 429 and rythme:
            return None
        r.raise_for_status()
        d = r.json()
        trouve.update(
            tmdb_title=d.get("title") or d.get("name") or "",
            tmdb_year=(d.get("release_date") or d.get("first_air_date") or "")[:4] or None,
            tmdb_origin=_extract_origin(d),
            genre_ids=[int(g["id"]) for g in d.get("genres") or [] if g.get("id")])
    except InterruptedError:
        raise
    except Exception as exc:
        _log.debug("Fiche retenue %s/%s : %s", genre, numero, type(exc).__name__)
    return trouve


# ── Public helpers ────────────────────────────────────────────────────────────

def tmdb_lookup_by_id(tmdb_id: int, item_type: str) -> dict | None:
    """Fetch title and year for a known TMDB ID via /movie/{id} or /tv/{id}.

    For file-type items (single episodes), both endpoints are tried in order
    (movie first, then tv) because the user may have entered a TV show ID for
    a file-type item — the type field alone is not reliable for episodes.

    When the primary endpoint returns a result without origin country, the
    function continues to the next candidate so that a TV endpoint with a
    populated origin_country takes precedence.

    Returns {"tmdb_id": int, "tmdb_title": str, "tmdb_year": str|None,
             "tmdb_origin": str} or None.
    """
    headers, auth_params = _tmdb_auth()
    if not headers and not auth_params:
        return None

    primary = "tv" if item_type in _TV_TYPES else "movie"
    # For file/collection types, also try tv in case the user entered a series ID.
    candidates = [primary] if primary == "tv" else [primary, "tv"]
    params = {**auth_params, "language": "fr-FR"}

    best: dict | None = None
    for cat in candidates:
        try:
            r = requests.get(f"{_TMDB_BASE}/{cat}/{tmdb_id}",
                             headers=headers, params=params, timeout=8)
            if r.status_code == 404:
                continue
            r.raise_for_status()
            d      = r.json()
            title  = d.get("title") or d.get("name") or ""
            date   = d.get("release_date") or d.get("first_air_date") or ""
            year   = date[:4] if date else None
            origin = _extract_origin(d)
            gids   = [int(g["id"]) for g in (d.get("genres") or []) if g.get("id")]
            if title:
                result = {
                    "tmdb_id":     tmdb_id,
                    "tmdb_title":  title,
                    "tmdb_year":   year,
                    "tmdb_origin": origin,
                    "genre_ids":   gids,
                }
                if origin:
                    return result  # has origin — no need to try further
                if best is None:
                    best = result  # valid but no origin — keep as fallback
        except Exception as exc:
            _log.debug("tmdb_lookup_by_id %s/%s failed: %s", cat, tmdb_id, exc)

    return best


def get_tmdb_english_title(tmdb_id: int, item_type: str) -> str | None:
    """Fetch the English (en-US) title for a TMDB ID.

    Used by the normalizer to get the international title for non-French films.
    Returns None when credentials are absent, the ID is unknown, or the call fails.
    A simple in-process dict cache avoids redundant requests within a server session.
    """
    cache_key = (tmdb_id, item_type)
    if cache_key in _en_title_cache:
        return _en_title_cache[cache_key]

    headers, auth_params = _tmdb_auth()
    if not headers and not auth_params:
        return None

    primary    = "tv" if item_type in _TV_TYPES else "movie"
    candidates = [primary] if primary == "tv" else [primary, "tv"]
    params     = {**auth_params, "language": "en-US"}

    for cat in candidates:
        try:
            r = requests.get(
                f"{_TMDB_BASE}/{cat}/{tmdb_id}",
                headers=headers, params=params, timeout=8,
            )
            if r.status_code == 404:
                continue
            r.raise_for_status()
            d     = r.json()
            title = d.get("title") or d.get("name") or ""
            if title:
                _en_title_cache[cache_key] = title
                return title
        except Exception as exc:
            _log.debug("get_tmdb_english_title %s/%s: %s", cat, tmdb_id, exc)

    _en_title_cache[cache_key] = None
    return None


def _find_season_for_abs_ep(tmdb_id: int, abs_ep: int,
                            headers: dict, params: dict) -> tuple[int | None, int | None]:
    """Return (season_num, ep_in_season) by accumulating TMDB season episode counts.

    Makes a single /tv/{id} call to get all seasons' episode_count, then walks
    them in order to find which season contains absolute episode abs_ep.
    Season 0 (specials) is excluded from the count.
    Results are cached in-process.
    """
    key = (tmdb_id, abs_ep)
    if key in _season_ep_cache:
        return _season_ep_cache[key]
    try:
        r = requests.get(f"{_TMDB_BASE}/tv/{tmdb_id}",
                         headers=headers,
                         params={**params, "language": "fr-FR"},
                         timeout=5)
        if not r.ok:
            _season_ep_cache[key] = (None, None)
            return None, None
        seasons = sorted(
            (s for s in (r.json().get("seasons") or []) if (s.get("season_number") or 0) > 0),
            key=lambda s: s["season_number"],
        )
        cumulative = 0
        for s in seasons:
            count = s.get("episode_count") or 0
            if cumulative < abs_ep <= cumulative + count:
                result: tuple = (s["season_number"], abs_ep - cumulative)
                _season_ep_cache[key] = result
                return result
            cumulative += count
    except Exception as exc:
        _log.debug("_find_season_for_abs_ep tmdb=%s ep=%s: %s", tmdb_id, abs_ep, exc)
    _season_ep_cache[key] = (None, None)
    return None, None


def _tag_ok_simple(tag: str, valid_tags: list) -> bool:
    """True if tag is valid against valid_tags (case-insensitive), or if no filtering configured."""
    if not valid_tags:
        return True
    return tag.upper() in {t.upper() for t in valid_tags}


def apply_documentary_tag(item: dict, result: dict, valid_tags: list | None = None) -> None:
    """Set tag='DOC' on item when TMDB genre_id 99 (documentary) is present in result.

    La validité reste celle de la vraie équipe, relue dans le nom (le tag peut
    déjà valoir « DOC »). Une ligne déjà valide le reste (règles du scan).
    """
    if _TMDB_GENRE_DOCUMENTARY in (result.get("genre_ids") or []):
        from core.scanner import _VIDEO_EXTS, _tag
        nom = item.get("name") or Path(item.get("path", "")).name
        if Path(nom).suffix.lower() in _VIDEO_EXTS:
            nom = Path(nom).stem
        item["tag"] = "DOC"
        item["tag_valid"] = bool(item.get("tag_valid")) or _tag_ok_simple(_tag(nom), valid_tags or [])


def search_tmdb_item(name: str, item_type: str, rythme=None) -> dict | None:
    """Search TMDB for *name* (a release/folder name).

    Returns {"tmdb_id": int, "tmdb_title": str, "tmdb_year": str|None} or None.
    """
    category = "tv" if item_type in _TV_TYPES else "movie"
    title, year = _parse_title_year(name)
    if not title:
        return None
    return _tmdb_search(title, year, category, rythme)


def enrich_items_with_tmdb(items: list, *, socketio=None, valid_tags: list | None = None,
                           rythme=None) -> list:
    """Add tmdb_id / tmdb_title to pending items that don't already have one.

    Runs lookups concurrently (max 4 threads, 8 s timeout each).
    Items with type 'collection' use the folder name (not individual files).
    Emits scan_progress "tmdb" events if *socketio* is provided.
    Items already carrying a non-zero tmdb_id are left untouched.
    With *rythme*, a 429 stops the remaining lookups ; the caller waits and calls again.
    Un numéro retenu pour ce titre (``core.numeros``) passe avant la recherche.
    When TMDB genre_id 99 (documentary) is detected, tag is automatically set to 'DOC'.
    """
    to_enrich = [
        (i, it)
        for i, it in enumerate(items)
        if it.get("status") in ("pending", "duplicate_ask")
        and it.get("type") != "collection"    # un numéro par film : voir numero_du_film
        and not (it.get("tmdb_id") or 0)
    ]
    if not to_enrich:
        return items

    # Check credentials once before spawning threads
    headers, params = _tmdb_auth()
    if not headers and not params:
        _log.debug("enrich_items_with_tmdb: pas de credentials TMDB — skip")
        return items

    from core import numeros
    retenus   = numeros.tous()
    fiches: dict = {}           # numéro retenu -> sa fiche : dix épisodes, une requête
    total     = len(to_enrich)
    done      = [0]
    done_lock = threading.Lock()

    def _enrich_one(idx_item):
        idx, it = idx_item
        name = it.get("name") or Path(it.get("path", "")).name
        if rythme and rythme.attente:
            return idx, None
        options = {"rythme": rythme} if rythme else {}
        retenu = numeros.pour(it, retenus)
        if retenu:
            cle = retenu["genre"], retenu["id"]
            result = fiches.get(cle) or _fiche_retenue(*cle, rythme)
            if result:
                fiches[cle] = result
        else:
            result = search_tmdb_item(name, _item_search_type(it), **options)
        with done_lock:
            done[0] += 1
            n = done[0]
        if socketio:
            socketio.emit("scan_progress", {
                "phase": "tmdb",
                "done":  n,
                "total": total,
            })
        return idx, result

    with ThreadPoolExecutor(max_workers=4) as ex:
        futures = {ex.submit(_enrich_one, entry): entry for entry in to_enrich}
        for fut in as_completed(futures):
            try:
                idx, result = fut.result()
            except Exception as exc:
                _log.debug("tmdb enrich thread error: %s", exc)
                continue
            if result and result.get("tmdb_id"):
                items[idx]["tmdb_id"]     = result["tmdb_id"]
                items[idx]["tmdb_title"]  = result.get("tmdb_title", "")
                if result.get("tmdb_retenu"):
                    items[idx]["tmdb_retenu"] = True
                if result.get("tmdb_year"):
                    items[idx]["tmdb_year"]   = result["tmdb_year"]
                if result.get("tmdb_origin"):
                    items[idx]["tmdb_origin"] = result["tmdb_origin"]
                apply_documentary_tag(items[idx], result, valid_tags)

    # Second pass: resolve season number for absolute-episode items (anime Exx notation)
    abs_ep_items = [
        (i, it) for i, it in enumerate(items)
        if it.get("absolute_episode") and it.get("tmdb_id") and it.get("episode_num")
        and it.get("season_num") is None   # déjà converti : ne pas recommencer
    ]
    if abs_ep_items:
        for i, it in abs_ep_items:
            abs_ep = it["episode_num"]
            season_num, ep_in_season = _find_season_for_abs_ep(
                it["tmdb_id"], abs_ep, headers, params
            )
            if season_num is not None:
                items[i]["season_num"]  = season_num
                items[i]["episode_num"] = ep_in_season
                _log.debug(
                    "Abs ep E%s → S%02dE%02d (tmdb_id=%s name=%s)",
                    abs_ep, season_num, ep_in_season, it["tmdb_id"], it.get("name"),
                )

    return items


# ── Numéro d'un film de collection ────────────────────────────────────────────
# Jamais deviné : « sur » demande une preuve, tout le reste se confirme dans la page.

_NUMERO_ECRIT_RE = re.compile(r"\{tmdb-(\d+)\}", re.I)
_ORDRE_RE = re.compile(r"^\s*\d{1,3}\s*[-.)_]+\s*")      # « 01 - », « 1. »


# Mots qui, après l'année, ne désignent pas autre chose que le film : technique, langue
# (déjà ôtée par ``version``), édition. Tout autre mot (« Making.Of », « Part.2 ») : à confirmer
_APRES_ANNEE = frozenset("""
    WEB WEBRIP BLURAY UHD UHDBLURAY 4K FHD REMUX HDR HDR10P HLG DV SDR 10BIT 10BITS 8BIT HFR 3D IMAX
    NF AMZN DSNP HMAX MAX ATVP LPCM PCM E-AC-3 DTS-X DTS-MA DTS-HDMA DTSHD-MA AD SUBS VOST
    EXTENDED DIRECTORS FINALCUT UNRATED UNCUT UNCENSORED REMASTER REMASTERED RESTORED CRITERION
    ANNIVERSARY COLLECTOR EDITION OPEN MATTE REPACK PROPER RERIP HYBRID CUSTOM INTERNAL COMPLETE
    DVD DVD5 DVD9 DVDRIP HDRIP HDTV TVRIP PAL NTSC XVID DIVX MPEG2 60FPS DUAL DUBBED AUDIO CR PMTP
    BLURAY-1080P BLURAY-2160P BLURAY-720P REMUX-1080P REMUX-2160P
""".split())
# « Heat.1995-CD2 » : une partie ou un bonus, pas une TEAM
_FAUSSE_TEAM_RE = re.compile(r"(?:CD|DVD|DIS[CK]|PART|PARTIE)[ ._-]?\d+|BONUS|MAKING.?OF|EXTRAS?", re.I)


def _rien_d_inconnu(nom: str) -> bool:
    """Après l'année du nom, rien que des mots connus (la TEAM est écartée)."""
    regles = saisons.regles()
    tige = re.sub(r"\.(mkv|mp4|avi|m2ts|ts|m4v)$", "", nom, flags=re.I)
    team = regles.team(tige)
    lue = regles.version(tige, team)
    # ``version`` part de la dernière année : elle doit être celle du titre (« Making.Of.2019 »)
    annees = regles._ANNEE_RE.findall(tige)
    return (lue is not None and lue[0] <= _APRES_ANNEE and not _FAUSSE_TEAM_RE.fullmatch(team)
            and annees[-1] == str(saisons.titres().lire(tige, "film").annee))


class _Echec(Exception):
    """Pas de réponse utilisable : « invalide » (404), « panne » ou « limite » (429)."""


def _lire_tmdb(chemin: str, params: dict, limite: threading.Event) -> dict:
    """GET TMDB sans attente : après un 429, *limite* est posé et plus rien n'est demandé."""
    if limite.is_set():
        raise _Echec("limite")
    headers, auth_params = _tmdb_auth()
    if not headers and not auth_params:
        raise _Echec("panne")
    try:
        r = requests.get(f"{_TMDB_BASE}/{chemin}", headers=headers,
                         params={**auth_params, **params}, timeout=8)
        if r.status_code == 429:
            limite.set()
            raise _Echec("limite")
        if r.status_code == 404:
            raise _Echec("invalide")
        r.raise_for_status()
        return r.json()
    except _Echec:
        raise
    except Exception as exc:
        _log.debug("TMDB %s : %s", chemin, type(exc).__name__)
        raise _Echec("panne") from None


def saison_retenue(pack, limite: threading.Event, numero: int = 0) -> dict | None:
    """Pourquoi ce pack ne part pas tout seul (``completude.verifier``), ``None`` : complet.

    ``numero`` : celui retenu pour cette série, au lieu d'une recherche par titre.
    """
    regle = saisons.completude()

    def demander(chemin, params):
        try:
            return _lire_tmdb(chemin, params, limite)
        except _Echec as exc:
            raise (regle.Absent if str(exc) == "invalide" else regle.Panne) from None

    return regle.verifier(pack, demander, numero=numero)


def _fiche_exacte(numero: int, genre: str, limite: threading.Event) -> dict:
    """La fiche de ce numéro, film ou série selon *genre* : jamais l'autre à la place."""
    d = _lire_tmdb(f"{genre}/{numero}", {"language": "fr-FR"}, limite)
    return {
        "id":      numero,
        "genre":   genre,
        "titre":   d.get("title") or d.get("name") or "",
        "annee":   (d.get("release_date") or d.get("first_air_date") or "")[:4],
        "origine": _extract_origin(d),
        "doc":     any(g.get("id") == _TMDB_GENRE_DOCUMENTARY for g in d.get("genres") or []),
    }


def _candidats(titre: str, annee: str, genre: str, limite: threading.Event) -> "tuple[list, bool]":
    """Fiches trouvées avec et sans l'année, avec leurs titres français, anglais et d'origine ;
    et si la recherche avec l'année a d'autres pages (des rivales peuvent y être)."""
    trouves: dict = {}
    tronque = False
    cle_annee = "first_air_date_year" if genre == "tv" else "primary_release_year"
    for langue in ("fr-FR", "en-US"):
        for filtre in dict.fromkeys((annee, "")):
            params = {"query": titre, "language": langue, **({cle_annee: filtre} if filtre else {})}
            page = _lire_tmdb(f"search/{genre}", params, limite)
            tronque = tronque or bool(filtre) and (page.get("total_pages") or 1) > 1
            for r in page.get("results") or []:
                date = r.get("release_date") or r.get("first_air_date") or ""
                fiche = trouves.setdefault(r["id"], {"id": r["id"], "annee": date[:4], "titres": []})
                fiche["titres"] += filter(None, (r.get("title") or r.get("name"),
                                                 r.get("original_title") or r.get("original_name")))
    return list(trouves.values()), tronque


def _choisir(local, candidats: list) -> "tuple[int, bool]":
    """(numéro de la meilleure fiche, est-elle certaine) pour le titre *local*."""
    titres = saisons.titres()
    mots = set(local.elements)
    notes = []
    for rang, c in enumerate(candidats):
        lus = [titres.lire(f"{t} {c['annee']}".strip(), "film") for t in c["titres"]]
        ecart = abs(int(c["annee"]) - int(local.annee)) if c["annee"] and local.annee else 99
        attendu = local if ecart == 0 else local._replace(annee="")
        verdicts = {titres.comparer_titres(attendu, lu) for lu in lus}
        niveau = 0 if titres.MEME in verdicts else 1 if titres.DOUTE in verdicts else 2
        contient = any(mots <= set(lu.elements) for lu in lus)
        notes.append((niveau, ecart, rang, c["id"], contient))
    meilleure = min(notes)
    niveau, ecart, rang = meilleure[:3]
    # Une rivale : même année avec tous les mots du titre, ou même titre à un an près
    certain = niveau == 0 and ecart == 0 and not any(
        n[2] != rang and (n[1] == 0 and (n[0] == 0 or n[4]) or n[0] == 0 and n[1] == 1)
        for n in notes)
    return meilleure[3], certain


def numero_du_film(nom: str, genre: str, limite: threading.Event) -> dict:
    """Numéro proposé pour le fichier *nom* (« movie » ou « tv »).

    ``etat`` : « sur », « a_confirmer », « absent », « invalide », « panne » ou « limite ».
    """
    ecrit = _NUMERO_ECRIT_RE.search(nom)
    try:
        if ecrit:       # « {tmdb-671} » dans le nom du fichier
            return {"etat": "sur", **_fiche_exacte(int(ecrit.group(1)), genre, limite)}
        titres = saisons.titres()
        for essai in dict.fromkeys((nom, _ORDRE_RE.sub("", nom))):
            local = titres.lire(essai, "film" if genre == "movie" else "")
            candidats, tronque = (_candidats(local.ecrit, local.annee, genre, limite)
                                  if local.ecrit else ([], False))
            if candidats:
                numero, certain = _choisir(local, candidats)
                # Sans son numéro d'ordre, ou avec un mot inconnu après l'année : à confirmer
                certain = (certain and essai == nom and not tronque
                           and (genre == "tv" or _rien_d_inconnu(nom)))
                return {"etat": "sur" if certain else "a_confirmer",
                        **_fiche_exacte(numero, genre, limite)}
        return {"etat": "absent", "genre": genre}
    except _Echec as exc:
        numero = {"id": int(ecrit.group(1))} if ecrit else {}
        return {"etat": str(exc), "genre": genre, **numero}
    except Exception as exc:
        _log.warning("Numéro TMDB de %r : %s", nom, type(exc).__name__)
        return {"etat": "panne", "genre": genre}


def numero_saisi(numero, genre: str, limite: threading.Event) -> dict:
    """Numéro tapé par l'utilisateur : la fiche est relue, et reste à confirmer."""
    if not isinstance(numero, int) or numero <= 0:
        return {"etat": "absent", "genre": genre}
    try:
        return {"etat": "a_confirmer", **_fiche_exacte(numero, genre, limite)}
    except _Echec as exc:
        return {"etat": str(exc), "genre": genre, "id": numero}


# ── Les films d'une collection (page et envoi automatique) ────────────────────

# Même lecture que _genreNom dans dashboard-jobs.js. « 10x10.2018 » (en tête, ou suivi d'une
# année) est un titre, pas un épisode
_EPISODE_RE = re.compile(
    r"(?<![A-Za-z0-9])(?:S\d{1,3}(?:[ ._]?E\d{1,4})?|(?<!^)\d{1,2}x\d{2,3}(?![ ._(-]*(?:19|20)\d\d))"
    r"(?![A-Za-z0-9])", re.I)


def genre_du_nom(nom: str) -> str:
    """« tv » pour un épisode rangé dans une collection, « movie » sinon."""
    return "tv" if _EPISODE_RE.search(nom) else "movie"


_IDENTIFIANT_RE = re.compile(r"\s*\.?\{(?:tmdb|imdb|igdb)-\d+\}", re.I)


def _oeuvre(chemin: str) -> tuple:
    """Titre, année et épisode écrits : pour repérer un film en double (CD1 et CD2)."""
    nom = Path(chemin).name
    episode = _EPISODE_RE.search(nom)
    lu = saisons.titres().lire(nom, "" if episode else "film")
    return lu.entiers, lu.annee, episode.group().upper() if episode else ""


def numeros_des_films(item: dict, limite: threading.Event, normaliser, *, anglais=False) -> dict:
    """{chemin: fiche proposée} des films d'une collection, quatre recherches à la fois.

    ``numeros`` : numéros tapés dans la fenêtre ; ``noms`` : noms d'envoi saisis ;
    ``anglais`` : ajoute le titre anglais, pour la fenêtre des noms.
    """
    fichiers = item.get("files") or []
    noms, numeros = item.get("noms") or {}, item.get("numeros") or {}

    def nom_propose(chemin):
        nom = _IDENTIFIANT_RE.sub("", Path(chemin).name)
        try:
            return normaliser(nom, torrent_pack=False)
        except Exception:
            return nom

    def chercher(chemin):
        # Lu sur le nom d'envoi, comme à l'envoi : « Titre.Saison.1 » y devient « S01 »
        genre = genre_du_nom(noms.get(chemin) or nom_propose(chemin))
        if chemin in numeros:
            film = numero_saisi(numeros[chemin], genre, limite)
        else:
            film = numero_du_film(Path(chemin).name, genre, limite)
        origines = {o.strip().upper() for o in film.get("origine", "").split(",")}
        if anglais and "titre" in film and "FR" not in origines and not limite.is_set():
            film["titre_anglais"] = get_tmdb_english_title(
                film["id"], "season" if genre == "tv" else "file")
        return film

    with ThreadPoolExecutor(max_workers=4) as ex:
        films = dict(zip(fichiers, ex.map(chercher, fichiers)))
    # Deux fichiers pour une œuvre (making-of, CD1 et CD2), même si l'un est déjà parti
    partis = {_oeuvre(f) for f in item.get("films_partis") or []}
    cles = {f: (film["genre"], film.get("id"), _oeuvre(f)[2]) for f, film in films.items()}
    for chemin, film in films.items():
        partage = list(cles.values()).count(cles[chemin]) > 1 or _oeuvre(chemin) in partis
        if film["etat"] == "sur" and partage:
            film["etat"] = "a_confirmer"
    return films


def film_en_job(item: dict, chemin: str, film: dict, nom_saisi: str = "") -> dict:
    """L'élément d'un film de la collection *item*, avec le numéro de SA fiche."""
    return {
        **item,
        # Rien du dossier : ni numéro, ni titre, ni année, ni origine
        "tmdb_id":     film["id"],
        "tmdb_genre":  film["genre"],
        "tmdb_saisi":  film["id"] if film.get("saisi") else 0,
        "tmdb_origin": film.get("origine", ""),
        "tmdb_title":  "",
        "tmdb_year":   None,
        "custom_name": nom_saisi,
        "film_names":  {},
        "film_tmdb":   {},
        "id":      str(uuid.uuid4()),
        "path":    chemin,
        "name":    Path(chemin).name,
        "type":    "file",
        "status":  "pending",
        "seasons": [],
        "files":   [],
    }
