"""Auto-scan scheduler — periodic background folder scan.

Uses a threading.Event for interruptible sleeps so config changes
(enabled/interval) take effect within seconds rather than waiting
for the current sleep to expire.  Call wakeup() or reload() after
saving the config to force an immediate re-check.
"""
import logging
import os
import threading
import time
from datetime import datetime

from core import envoi, numeros, serie
from core.conf import _module_cli, episode_1_voulu, load_web_config, tags_d_analyse
from core.fluide import disque, souffler

_log   = logging.getLogger("core.autoscan")
_lock  = threading.Lock()
_event = threading.Event()   # set to interrupt the current sleep early


class _State:
    last_run:   str | None = None
    last_count: int = 0
    enabled:    bool = False
    interval_m: int = 60


_state = _State()

_LOT = 5   # candidats contrôlés à la fois avant un envoi automatique
_reprise: str | None = None   # premier candidat non contrôlé au dernier 429

# Collections, en mémoire : numéros trouvés (tant que les fichiers ne changent pas) et
# celles que l'envoi automatique retient, avec la raison montrée sur la page
_numeros: dict = {}    # dossier -> (empreinte des fichiers, {film: fiche})
# dossier -> {"films": [films pas sûrs], "panne": bool}, ou {"raison": code} d'une
# release pas encore prête ou d'une saison pas complète ({"n", "sur"} en plus)
_attentes: dict = {}

_STABLE_S = 60      # une release part si elle n'a pas bougé pendant ce temps
_REPOS_S = 300      # avant de redemander à un service qui n'a pas répondu
_JUGE_S = 86_400    # avant de redemander si une release écartée l'est toujours
_SOUVENT_S = 300    # intervalle plus court : la page et le journal seulement si ça change
_suivi = None       # common.stabilite.Suivi, créé au premier envoi automatique
_juges: dict = {}   # chemin -> (empreinte, ne rien redemander avant)
_complets: dict = {}    # chemin -> empreinte d'un pack complet selon TMDB
_generation = 0, 0  # réglages et numéros TMDB retenus (``generation``) avec lesquels ces jugements sont faits
_pause = 0.0        # après un 429 : pas de vague avant cet instant (time.monotonic)
_montre = None      # dernière analyse annoncée à la page
_suspension = None  # dernière raison écrite au journal


def get_status() -> dict:
    with _lock:
        return {
            "enabled":    _state.enabled,
            "interval_m": _state.interval_m,
            "last_run":   _state.last_run,
            "last_count": _state.last_count,
            "collections": dict(_attentes),
            "arret": serie.etat(),
            "envoi": envoi.etat(),
        }


def wakeup() -> None:
    """Interrupt the current inter-scan sleep (e.g. after a config change)."""
    _event.set()


def _do_scan() -> None:
    global _generation, _montre, _pause, _suspension
    from extensions import socketio
    from core.scanner import scan_source
    from core.duplicate import marquer_en_attente

    cfg = load_web_config()
    src = cfg.get("source_folder", "")
    souvent = envoi.intervalle(cfg) < _SOUVENT_S
    if not src:
        if not souvent or _montre != "sans dossier":
            _log.warning("Auto-scan: source_folder non configuré — ignoré")
        _montre = "sans dossier"
        return

    _log.log(logging.DEBUG if souvent else logging.INFO, "Auto-scan démarré sur %s", src)
    items_result = []

    def analyser():
        return scan_source(src, tags_d_analyse(), cfg.get("rules", {}), include_history=False,
                           recursive=cfg.get("recursive_scan", False))

    try:
        if not souvent:
            socketio.emit("scan_progress", {"phase": "scanning"})
        items, err, skipped = analyser()
        if not souvent:
            socketio.emit("scan_progress", {"phase": "done"})
        if err:
            if not souvent or _montre != err:
                _log.error("Auto-scan erreur : %s", err)
            _montre = err
            return

        # Aucun doublon n'est cherché ici : la page doit le savoir (copies marquées)
        pour_la_page = [dict(i) for i in items]
        marquer_en_attente(pour_la_page)
        items_result = items
        to_upload = len([i for i in items if i.get("status") == "pending"])
        ran_at    = datetime.now().astimezone().isoformat()

        with _lock:
            _state.last_run   = ran_at
            _state.last_count = to_upload

        resume = (src, envoi.connexions, [{**i, "id": ""} for i in pour_la_page], skipped)
        if not souvent or resume != _montre:
            _montre = resume
            socketio.emit("auto_scan_done", {
                "items":     pour_la_page,
                "skipped":   skipped,
                "ran_at":    ran_at,
                "to_upload": to_upload,
            })
            _log.info("Auto-scan terminé : %d items, %d à uploader", len(items), to_upload)
    except Exception as exc:
        _log.exception("Auto-scan exception : %s", exc)
        try:
            from extensions import socketio as _sio
            _sio.emit("scan_progress", {"phase": "done"})
        except Exception:
            pass
        return

    # ── Auto-upload (G) ──────────────────────────────────────────────────────
    recursif = bool(cfg.get("recursive_scan", False))
    try:
        allume, raison = envoi.verifier()
        if not allume:
            _oublier_attentes()
            serie.reprendre()
            return
        if raison:
            if raison != _suspension or not souvent:
                _log.warning("Auto-upload suspendu : %s", raison)
            _suspension = raison
            _oublier_attentes()
            return
        _suspension = None
        frais = envoi.reglages()
        # Une vague au plus par intervalle, et sur le dossier encore réglé
        if not envoi.permis(src, recursif) or not envoi.vague_due(envoi.intervalle(frais)):
            return
        if _generation != (envoi.generation, numeros.generation):
            if _generation[0] != envoi.generation:      # un numéro retenu ne lève pas une pause
                _pause = 0.0
            _generation = envoi.generation, numeros.generation
            _juges.clear()
            _complets.clear()
        if time.monotonic() < _pause:
            return
        arretee = serie.arretee()
        pending = _jamais_tentes([i for i in items_result if i.get("status") == "pending"])
        connues, suivis = envoi.equipes_suivies(), []
        avec_episode_1 = episode_1_voulu()
        for item in pending:
            item = {**item, "episode_1": avec_episode_1}
            if envoi.toutes_suivies(item, envoi.equipes_envoyees(item), connues):
                suivis.append(item)
            souffler()
        pending = suivis
        with serie.verrou:
            # Relu : le parcours du disque a pu durer
            frais = envoi.reglages()
            if not envoi.permis(src, recursif) or not envoi.vague_due(envoi.intervalle(frais)):
                return
            vague = envoi.noter_vague()
    except Exception as exc:
        _log.exception("Auto-upload abandonné : historique ou réglages illisibles — %s", exc)
        return
    _oublier_attentes(sauf={i.get("path") for i in pending})
    if not pending or arretee:
        envoi.publier()
        return

    try:
        import uuid
        from core.conf import VENV_BIN
        from core.job import Job, ajouter_job

        u3d_bin = str(VENV_BIN) if VENV_BIN.exists() else "unit3dup"
        created, lances = [], 0     # lances : commandes d'envoi de la vague
        finie = False               # la vague ne vaut plus

        pending, empreintes = _pretes(
            pending, lambda: envoi.vague_en_cours(vague, src, recursif),
            lambda: (items_result, analyser()[0]))

        global _reprise
        # Après un 429 : commencer au candidat non contrôlé, puis faire le tour
        debut = next((n for n, i in enumerate(pending) if i.get("path") == _reprise), 0)
        pending = pending[debut:] + pending[:debut]
        _reprise = None

        _recontroler(pending)
        valid_tags = tags_d_analyse()
        limite_tmdb = threading.Event()     # un 429 de TMDB : plus de recherche ce cycle
        for debut in range(0, len(pending), _LOT):
            if (finie or serie.etat() or lances >= envoi.maximum_relu()
                    or not envoi.vague_en_cours(vague, src, recursif)):
                break
            # Une collection compte pour un candidat ; pas sûre, elle n'a aucun élément
            lot = [_films_de(item, limite_tmdb) if item.get("type") == "collection"
                   else [{**item, "id": str(uuid.uuid4()), "status": "pending", **_numero_retenu(item)}]
                   if _saison_complete(item, empreintes, limite_tmdb) else []
                   for item in pending[debut:debut + _LOT]]
            unites = [u for c in lot for u in c]
            for candidat, a_creer in zip(pending[debut:], lot):
                if not a_creer and _attentes.get(candidat["path"], {}).get("panne"):
                    _juger(candidat, empreintes, _REPOS_S)
            if not unites:
                continue
            a_envoyer, non_verifies, limite = _controler(unites, valid_tags)
            for n, a_creer in enumerate(lot):
                # Ce que le contrôle « déjà en ligne » refuse ne compte pas dans le quota
                if finie or lances >= envoi.maximum_relu():
                    break
                candidat = pending[debut + n]
                if a_creer and not limite and not any(u["id"] in a_envoyer for u in a_creer):
                    sans_reponse = any(u["id"] in non_verifies for u in a_creer)
                    _juger(candidat, empreintes, _REPOS_S if sans_reponse else _JUGE_S)
                # Le dossier n'est cherché que si des films de la collection allaient partir
                if (candidat.get("type") == "collection"
                        and any(u["id"] in a_envoyer for u in a_creer)):
                    libre = False
                    if not limite:      # plus de requête après un 429
                        libre, limite = _collection_libre(candidat)
                    if not libre:
                        if limite:      # la reprise repart d'elle
                            non_verifies.update(u["id"] for u in a_creer)
                        else:
                            _juger(candidat, empreintes, _REPOS_S if libre is None else _JUGE_S)
                        continue
                # Décoché pendant la vague : l'épisode 1 ne part plus
                jobs = [Job({**u, "auto": True, "episode_1": u.get("episode_1", True) and episode_1_voulu()},
                            u3d_bin, False)
                        for u in a_creer if u["id"] in a_envoyer]
                avant, total = lances, sum(len(j._commands()) for j in jobs)
                for job in jobs:
                    envoyees = envoi.equipes_envoyees(job.item)
                    with serie.verrou:
                        # Un job vient d'être refusé, ou la vague ne vaut plus
                        if serie.etat() or not envoi.vague_en_cours(vague, src, recursif):
                            finie = True
                            break
                        # Jamais coupé : plus gros que le maximum, il part seul dans sa vague
                        maxi = envoi.maximum_relu()
                        if avant >= maxi or (avant and avant + total > maxi):
                            break
                        # L'équipe a pu être retirée depuis le tri
                        if not envoi.job_permis(job.item, envoyees):
                            continue
                        raison = ajouter_job(job)
                    if raison:
                        _log.info("Auto-upload : %r pas envoyé, %s", job.item.get("name"), raison)
                        _juger(candidat, empreintes, _REPOS_S)
                    else:
                        created.append(job)
                        lances += len(job._commands())
            if limite:
                _log.warning("Auto-upload arrêté : rate-limit 429 du tracker")
                _pause = time.monotonic() + _REPOS_S
                suite = next((debut + n for n, c in enumerate(lot)
                              if any(u["id"] in non_verifies for u in c)), debut + _LOT)
                _reprise = pending[suite]["path"] if suite < len(pending) else None
                break

        envoi.noter_envoyes(lances)
        envoi.publier()
        if created:
            from extensions import socketio as _sio
            # Sans ceux qu'un arrêt de la série vient de retirer
            from shared import _jobs, _jobs_lock
            with _jobs_lock:
                gardes = [j for j in created if j.id in _jobs or j.status != "cancelled"]
            _sio.emit("job_list", [j.to_dict() for j in gardes])
            _log.info("Auto-upload : %d jobs créés (%d éléments à envoyer)",
                      len(created), len(pending))
    except Exception as exc:
        _log.exception("Auto-upload : erreur création jobs — %s", exc)


def _juger(candidat: dict, empreintes: dict, duree: float) -> None:
    """Écarté : rien n'est redemandé pour lui avant ``duree``, sauf si ses fichiers changent."""
    chemin = candidat["path"]
    if _generation != (envoi.generation, numeros.generation):     # réglages enregistrés pendant la vague
        return
    _juges[chemin] = (empreintes.get(chemin), time.monotonic() + duree)


def _lire(lire, chemin: str, episode: "str | None") -> tuple:
    """Disque seul. L'épisode S01E01 d'une intégrale peut être dans le dossier voisin."""
    empreinte, raison = lire(chemin)
    if empreinte and episode and not os.path.abspath(episode).startswith(
            os.path.join(os.path.abspath(chemin), "")):
        voisin, raison_voisin = lire(episode)
        empreinte, raison = voisin and empreinte + voisin, raison or raison_voisin
    return empreinte, raison


def _numero_retenu(item: dict) -> dict:
    """Le numéro TMDB que l'utilisateur a déjà donné pour ce titre ; rien sinon."""
    retenu = numeros.pour(item)
    return {"tmdb_id": retenu["id"], "tmdb_retenu": True} if retenu else {}


def _saison_complete(item: dict, empreintes: dict, limite: threading.Event) -> bool:
    """Un pack ne part que si TMDB confirme tous ses épisodes ; vrai pour le reste."""
    from core import saisons
    from core.tmdb_search import saison_retenue

    chemin = item["path"]
    if chemin in _complets and _complets[chemin] == empreintes.get(chemin):
        return True
    try:
        pack = disque(saisons.completude().lire_pack, chemin)
        numero = _numero_retenu(item).get("tmdb_id")
        verdict = saison_retenue(pack, limite, **({"numero": numero} if numero else {}))
    except Exception as exc:
        _log.warning("Auto-upload : saison de %r illisible — %s", item.get("name"), type(exc).__name__)
        verdict = {"raison": "saison_a_verifier"}
    if verdict is None:
        if pack:
            _complets[chemin] = empreintes.get(chemin)
        return True
    if _attentes.get(chemin) != verdict:
        _log.warning("Auto-upload : %r pas envoyé, %s", item.get("name"),
                     saisons.completude().texte(verdict))
    _noter_attente(chemin, verdict)
    if not verdict.get("panne"):        # une panne est notée avec celles des collections
        _juger(item, empreintes, _JUGE_S)
    return False


def _description(item: dict) -> tuple:
    """Ce que l'analyse a déduit des fichiers, et qui décide de l'envoi."""
    return tuple(item.get(c) for c in ("type", "seasons", "files", "films_partis", "episode_upload"))


def _pretes(pending: list, vaut, analyses) -> "tuple[list, dict]":
    """Les releases entières à contrôler, et leurs empreintes ; attend au plus ``_STABLE_S``.

    Une release pas prête n'est ni jugée ni en échec : la page dit pourquoi, et la vague
    suivante la regarde de nouveau. ``vaut()`` : la vague vaut encore. ``analyses()`` :
    l'analyse de départ et une nouvelle.
    """
    global _suivi
    stabilite = _module_cli("stabilite")
    if _suivi is None or _suivi.attente != _STABLE_S:
        _suivi = stabilite.Suivi(_STABLE_S)
    _suivi.garder(i["path"] for i in pending)
    for chemin in set(_juges) - {i["path"] for i in pending}:
        del _juges[chemin]
    for chemin in set(_complets) - {i["path"] for i in pending}:
        del _complets[chemin]

    lus, raisons = {}, {}

    def regarder(items):
        for item in items:
            chemin = item["path"]
            lus[chemin] = disque(_lire, stabilite.lire, chemin,
                                 item.get("episode_1") is not False and item.get("episode_upload"))
            raisons[chemin] = _suivi.observer(chemin, lus[chemin])

    def a_attendre():
        return [i for i in pending if raisons[i["path"]] == stabilite.COPIE]

    regarder(pending)
    # Un seul regard de plus : ce qui bouge encore attendra la vague suivante
    fin = time.monotonic() + max((_suivi.reste(i["path"]) for i in a_attendre()), default=0)
    changees = set()
    if fin > time.monotonic():
        while (reste := fin - time.monotonic()) > 0 and vaut():
            time.sleep(min(5, reste))
        # Un fichier arrivé entre l'analyse et le premier regard : la description (film,
        # collection…) est celle d'avant. Elle doit être la même que maintenant
        avant, apres = ({i["path"]: _description(i) for i in a} for a in analyses())
        changees = {c for c in (i["path"] for i in pending) if avant.get(c) != apres.get(c)}
    # Tout est relu : une release prête au premier regard a pu bouger depuis
    regarder(pending)
    raisons.update(dict.fromkeys(changees, stabilite.COPIE))

    empreintes = {c: lu[0] for c, lu in lus.items()}
    maintenant = time.monotonic()
    a_juger = []
    for item in pending:
        chemin = item["path"]
        juge = _juges.get(chemin)
        if raisons[chemin] or not juge or juge[0] != empreintes[chemin] or maintenant >= juge[1]:
            a_juger.append(item)

    pretes, incomplets = [], None
    for item in a_juger:
        chemin = item["path"]
        if not raisons[chemin]:
            if incomplets is None:
                from core.torrent import noms_incomplets
                incomplets = noms_incomplets()
            if stabilite.en_telechargement(chemin, empreintes[chemin], incomplets):
                raisons[chemin] = stabilite.TELECHARGEMENT
        if raisons[chemin]:
            _noter_attente(chemin, {"raison": raisons[chemin]})
            continue
        if "raison" in _attentes.get(chemin, {}):
            _noter_attente(chemin, None)
        pretes.append(item)
    return pretes, empreintes


def _recontroler(pending: list) -> None:
    """Avant une reprise, les « aucun doublon » retenus ne valent plus."""
    from core.db import db_dup_cache_oublier, db_history_reprises
    from core.duplicate import vider_memoire

    reprises = db_history_reprises()
    chemins = set()
    for i in pending:
        siens = [i.get("path"), *i.get("seasons", []), *(i.get("files") or [])]
        if reprises.intersection(siens):
            chemins.update(siens)
    if chemins:
        vider_memoire()
        db_dup_cache_oublier(chemins)


def _films_de(item: dict, limite: threading.Event) -> list:
    """Les films d'une collection, chacun avec son numéro ; aucun si un seul n'est pas sûr."""
    from core.conf import charger_cli
    from core.scanner import _parse_media_info, _parse_season_episode
    from core.tmdb_search import film_en_job, numeros_des_films

    dossier, fichiers = item["path"], item.get("files") or []
    try:
        etats = [os.stat(f) for f in fichiers]
        empreinte = ([(f, e.st_size, e.st_mtime_ns) for f, e in zip(fichiers, etats)],
                     item.get("films_partis") or [])
        connu = _numeros.get(dossier)
        if connu and connu[0] == empreinte:
            films = connu[1]
        else:
            charger_cli()
            from unit3dup.release_normalizer import normalize_release_name
            films = numeros_des_films(item, limite, normalize_release_name)
            # Une panne ou un 429 ne disent rien des films : nouvel essai au prochain cycle
            if not any(f["etat"] in ("panne", "limite") for f in films.values()):
                _numeros[dossier] = (empreinte, films)
    except Exception as exc:
        _log.warning("Auto-upload : numéros de %r illisibles — %s", item.get("name"), type(exc).__name__)
        films = {f: {"etat": "panne"} for f in fichiers}

    pas_surs = [f for f, film in films.items() if film["etat"] != "sur"]
    if pas_surs:
        panne = any(films[f]["etat"] in ("panne", "limite") for f in pas_surs)
        attente = {"films": pas_surs, "panne": panne}
        if _attentes.get(dossier) == attente:
            pass        # déjà dit au journal
        elif panne:
            _log.warning("Auto-upload : collection %r pas envoyée, TMDB indisponible : "
                         "nouvel essai au prochain cycle", item.get("name"))
        else:
            _log.warning("Auto-upload : collection %r pas envoyée, numéros TMDB à confirmer "
                         "pour %d film(s) : %s", item.get("name"), len(pas_surs),
                         ", ".join(os.path.basename(f) for f in pas_surs))
        _noter_attente(dossier, attente)
        return []
    _noter_attente(dossier, None)

    unites = []
    for chemin in fichiers:
        nom = os.path.basename(chemin)
        saison, episode = _parse_season_episode(nom)
        unites.append({**film_en_job(item, chemin, films[chemin]), **_parse_media_info(nom),
                       "season_num": saison, "episode_num": episode})
    return unites


def _noter_attente(dossier: str, attente: "dict | None") -> None:
    """Retient (ou oublie) la raison d'une collection, et prévient la page si elle change."""
    with _lock:
        if _attentes.get(dossier) == attente:
            return
        if attente:
            _attentes[dossier] = attente
        else:
            del _attentes[dossier]
        copie = dict(_attentes)
    from extensions import socketio
    socketio.emit("auto_scan_collections", copie)


def _oublier_attentes(sauf=frozenset()) -> None:
    for dossier in set(_attentes) - set(sauf):
        _noter_attente(dossier, None)


def _controler(unites: list, valid_tags: list) -> "tuple[set, set, bool]":
    """Cherche les doublons comme une analyse à la main, sur des copies.

    Rend les identifiants restés « pending » et vérifiés, ceux qui n'ont pas pu
    l'être, et si le tracker a répondu 429. Les jobs partent des éléments d'origine, sans le
    TMDB deviné ; ceux d'une collection ont déjà le leur, sûr, qui n'est pas recherché.
    """
    from core.duplicate import apply_duplicate_checks
    from core.tmdb_search import enrich_items_with_tmdb

    copies = enrich_items_with_tmdb([dict(u) for u in unites], valid_tags=valid_tags)
    copies, limite, _ = apply_duplicate_checks(copies)
    non_verifies = {c["id"] for c in copies if c.get("dup_non_verifie")}
    return ({c["id"] for c in copies if c.get("status") == "pending"} - non_verifies,
            non_verifies, limite)


def _collection_libre(item: dict) -> "tuple[bool | None, bool]":
    """(le dossier n'est pas en ligne, le tracker a répondu 429) ; ``None`` : sans réponse.

    La collection entière, sous le nom de son dossier, certaine ou possible. Ses films
    sont jugés un par un : ils n'en sont pas redemandés, et « N films sur M » ne
    retient rien. Sans réponse du tracker, rien ne part : nouvel essai au prochain cycle.
    """
    from core.duplicate import apply_duplicate_checks

    (ligne,), limite, _ = apply_duplicate_checks([{**item, "files": [], "status": "pending"}])
    if limite or ligne.get("dup_non_verifie"):
        _log.warning("Auto-upload : collection %r pas envoyée, recherche de son dossier sans "
                     "réponse : nouvel essai au prochain cycle", item.get("name"))
        return None, limite
    elif ligne.get("status") != "pending":
        _log.warning("Auto-upload : collection %r pas envoyée, elle est ou peut être déjà en "
                     "ligne en entier", item.get("name"))
    else:
        return True, False
    return False, limite


def _jamais_tentes(items: list) -> list:
    """Retire ce qu'un job a déjà tenté ou tient en file.

    Une release refusée, en erreur ou ignorée reste proposée aux scans : sans
    ce filtre, l'auto-upload la renverrait à chaque cycle. Seuls sont repris un refus
    temporaire, un nombre limité de fois, et une release ignorée faute de numéro TMDB,
    une fois par numéro retenu.
    """
    from core.conf import load_queue_state
    from core.db import db_history_outcome_paths, db_history_reprises, db_history_sans_numero
    from shared import _jobs, _jobs_lock

    # Les jobs avant l'historique : un job qui se termine pendant la lecture est
    # vu d'un côté ou de l'autre
    with _jobs_lock:
        jobs = list(_jobs.values())
        # En file, en cours, annulé par l'utilisateur, ou parti : jamais repris
        deja = {c for j in jobs if j.envoi or j.status in ("pending", "running", "cancelled")
                for c in j.chemins}
    # Encore en file sans être dans la liste : historique non écrit, liste vidée
    for item in load_queue_state().values():
        deja.update([item.get("path"), *item.get("seasons", [])])
    reprises = db_history_reprises()
    tentes = ({c for j in jobs for c in j.chemins} | db_history_outcome_paths()) - reprises
    # Rien n'est parti pour elles : l'historique garde le dernier résultat de chaque chemin
    ignorees = {c: essaye for c, essaye in db_history_sans_numero().items() if c not in deja}
    connus = numeros.tous() if ignorees else {}

    def deja_tente(item, siens):
        if deja.intersection(siens):
            return True
        bloquants = tentes.intersection(siens)
        if not bloquants or not bloquants <= ignorees.keys():
            return bool(bloquants)
        retenu = numeros.pour(item, connus)
        return retenu is None or any(retenu["id"] == ignorees[c] for c in bloquants)

    retenus = []
    for item in items:
        if item.get("type") == "collection":
            faits = deja | tentes
            files = [f for f in (item.get("files") or []) if f not in faits]
            if files and item.get("path") not in faits:
                # Les films écartés comptent comme partis : leur jumeau (CD2) n'est pas sûr
                partis = [*(item.get("films_partis") or []),
                          *(f for f in item.get("files") or [] if f in faits)]
                retenus.append({**item, "files": files, "films_partis": partis})
        elif not deja_tente(item, [item.get("path"), *item.get("seasons", [])]):
            retenus.append(item)
    return retenus


def _loop() -> None:
    # Initial 30-second delay to let Flask fully start up
    _event.wait(30)
    _event.clear()

    while True:
        cfg        = load_web_config()
        as_cfg     = cfg.get("auto_scan", {})
        enabled    = bool(as_cfg.get("enabled", False))
        interval_m = envoi.intervalle(cfg) // 60

        with _lock:
            _state.enabled    = enabled
            _state.interval_m = interval_m

        debut = time.monotonic()
        if enabled:
            _do_scan()
        else:
            _oublier_attentes()
            serie.reprendre()
            try:
                envoi.verifier()
            except Exception:
                _log.exception("Envoi automatique : état illisible")

        # Wait for the configured interval, but wake up early if _event is set
        _event.wait(_attente(interval_m * 60, time.monotonic() - debut))
        _event.clear()


def _attente(intervalle_s: int, passe: float = 0) -> float:
    """Avec l'envoi automatique, jusqu'à la prochaine vague : un réveil ne la repousse pas.

    ``passe`` : durée du tour qui finit, retirée de l'attente. Il en reste toujours le
    quart de l'intervalle : un tour plus long que lui ne tourne pas sans arrêt.
    """
    try:
        if envoi.actif(envoi.reglages()):
            reste = envoi.reste(intervalle_s)
            if 0 < reste < intervalle_s:    # vague manquée : pas de boucle serrée
                return reste
    except Exception:
        _log.exception("Envoi automatique : prochaine vague illisible")
    return max(intervalle_s - passe, intervalle_s / 4)


threading.Thread(target=_loop, daemon=True, name="AutoScan").start()
