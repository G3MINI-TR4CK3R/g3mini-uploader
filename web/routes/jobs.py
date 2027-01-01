import logging
import os
import re
import threading
import time
import uuid
from datetime import datetime
from pathlib import Path
from flask import Blueprint, abort, jsonify, request
from extensions import socketio
from shared import _jobs, _jobs_lock, _job_queue, _queue_cv
from core.conf import episode_1_voulu, load_web_config, tags_d_analyse, VENV_BIN, charger_cli
from core.job import EN_COURS, Job, ajouter_job, ancienne_collection, chemins_envoyes
from core.scanner import scan_source, in_aux_dir, s01e01_rank
from core.duplicate import apply_duplicate_checks, apply_phase4_checks, doublons_coupes, vider_memoire, _duplicate_skip_threshold_pct, _duplicate_cache_ttl_sec
from core.gemini_inventory import InventaireInterrompu, sync_gemini_inventory, invalidate_inventory_cache
from core.tmdb_search import (
    enrich_items_with_tmdb, apply_documentary_tag, film_en_job, numeros_des_films,
    genre_du_nom as _genre_du_nom, _EPISODE_RE, _IDENTIFIANT_RE,
)
from core.duplicate import marquer_en_attente
from core.suivi import Suivi, verifier
from core.db import db_scan_cache_get, db_scan_cache_set, db_scan_cache_clear

bp  = Blueprint("jobs", __name__)
_ID_RE = re.compile(r"[A-Za-z0-9_-]{1,64}")
_log = logging.getLogger("routes.jobs")

# ── Async scan task registry ───────────────────────────────────────────────────
_scan_tasks: dict = {}   # task_id -> {"status": "running"|"done"|"error", "result": dict|None, "error": str|None}
_scan_task_lock = threading.Lock()
# Un résultat fini reste relisible : une réponse perdue ou lente ne le détruit pas
_SCAN_GARDE_SEC = 30 * 60
_SCAN_GARDE_NB  = 3


def _purger_analyses() -> None:
    """Oublie les analyses finies trop vieilles ou trop nombreuses (verrou tenu)."""
    finies = sorted(((t["fin"], i) for i, t in _scan_tasks.items() if "fin" in t), reverse=True)
    limite = time.monotonic() - _SCAN_GARDE_SEC
    for rang, (fin, task_id) in enumerate(finies):
        if rang >= _SCAN_GARDE_NB or fin < limite:
            del _scan_tasks[task_id]


def _finir_analyse(task_id: str, status: str, **champs) -> None:
    with _scan_task_lock:
        if task_id in _scan_tasks:
            _scan_tasks[task_id].update(status=status, fin=time.monotonic(), **champs)
        _purger_analyses()


def _lancer_tache(travail, suivi: Suivi) -> str:
    """Analyse en fond : ``travail(task_id, cancel_ev)`` rend le résultat sans les lignes,
    ou None quand la tâche est annulée."""
    task_id   = str(uuid.uuid4())
    cancel_ev = threading.Event()
    with _scan_task_lock:
        _purger_analyses()
        _scan_tasks[task_id] = {"status": "running", "result": None, "error": None,
                                "cancel": cancel_ev, "suivi": suivi}

    def _run():
        try:
            result = travail(task_id, cancel_ev)
            if result is None:
                _finir_analyse(task_id, "cancelled")
                socketio.emit("scan_done", {"task_id": task_id, "cancelled": True})
                return
            _finir_analyse(task_id, "done", result=result)
            socketio.emit("scan_done", {"task_id": task_id})
        except (Exception, SystemExit) as exc:   # sans SystemExit, l'analyse resterait « en cours »
            # Le texte d'une exception peut contenir la clé API : le détail reste dans le journal
            erreur = str(exc) if isinstance(exc, _ErreurAnalyse) else type(exc).__name__
            if not isinstance(exc, _ErreurAnalyse):
                _log.exception("analyse %s: unexpected error — %s", task_id, exc)
            _finir_analyse(task_id, "error", error=erreur,
                           reglage="dossier" if isinstance(exc, _ErreurAnalyse) else None)
            socketio.emit("scan_done", {"task_id": task_id, "error": erreur})
        finally:
            socketio.emit("scan_progress", {"phase": "done"})

    threading.Thread(target=_run, daemon=True).start()
    return task_id


class _ErreurAnalyse(Exception):
    """Message destiné à la page : le dossier source ne convient pas."""


def _resultat(suivi: Suivi, fin: str) -> dict:
    return {
        "duplicate_skip_threshold_pct": _duplicate_skip_threshold_pct(),
        "duplicate_cache_ttl_sec":      _duplicate_cache_ttl_sec(),
        # Une limite 429 est attendue puis reprise : plus jamais d'abandon à ce titre
        "rate_limited":    False,
        "unchecked_paths": [i.get("path") for i in suivi.lignes() if i.get("dup_non_verifie")],
        "arret":           fin,   # "reseau" : le tracker ne répondait plus
    }


@bp.route("/api/scan", methods=["POST"])
def api_scan():
    d   = request.json or {}
    cfg = load_web_config()
    src = d.get("source_folder") or cfg.get("source_folder", "")
    if not src:
        return jsonify({"error": "source_folder non défini", "reglage": "dossier"}), 400
    include_history = bool(d.get("include_history", False))
    force_inventory = bool(d.get("force_inventory", False))
    recursive       = bool(d.get("recursive", cfg.get("recursive_scan", False)))
    suivi = Suivi()

    def travail(task_id, cancel_ev):
        socketio.emit("scan_progress", {"phase": "inventory", "page": 0, "fetched": 0})
        try:
            inv_added, inv_total, inv_cached = sync_gemini_inventory(
                src, force=force_inventory, recursive=recursive)
        except InventaireInterrompu:   # l'analyse locale reste utile, rien n'y sera « vérifié »
            inv_added, inv_total, inv_cached = 0, None, False   # None : rien à en dire
        if cancel_ev.is_set():
            return None

        socketio.emit("scan_progress", {"phase": "scanning"})
        vt = tags_d_analyse()
        items, err, skipped = scan_source(
            src, vt, cfg.get("rules", {}),
            include_history=include_history,
            recursive=recursive,
        )
        if err:
            raise _ErreurAnalyse(err)
        if cancel_ev.is_set():
            return None

        # Le tableau s'affiche tout de suite, rien n'y est encore vérifié
        marquer_en_attente(items)
        suivi.publier(items)
        socketio.emit("scan_lignes", {"task_id": task_id})

        fin = verifier(
            suivi, cancel_ev, apply_duplicate_checks,
            lambda paquet, rythme: enrich_items_with_tmdb(paquet, valid_tags=vt, rythme=rythme),
        )
        if fin == "annule":
            return None
        return {
            **_resultat(suivi, fin),
            "skipped":          skipped,
            "inventory_added":  inv_added,
            "inventory_total":  inv_total,
            "inventory_cached": inv_cached,
        }

    return jsonify({"task_id": _lancer_tache(travail, suivi)})


@bp.route("/api/scan/history")
def api_scan_history():
    """Éléments du dossier déjà dans l'historique : lecture locale, aucun appel réseau."""
    cfg = load_web_config()
    src = request.args.get("folder") or cfg.get("source_folder", "")
    if not src:
        return jsonify({"error": "source_folder non défini", "reglage": "dossier"}), 400
    items, err, _ = scan_source(src, tags_d_analyse(), cfg.get("rules", {}),
                                include_history=True, recursive=bool(cfg.get("recursive_scan", False)))
    if err:
        return jsonify({"error": err}), 404
    return jsonify({"items": [i for i in items if i["status"] == "history"]})


@bp.route("/api/scan/status/<task_id>")
def api_scan_status(task_id):
    """Sans ``depuis`` : état, et résultat complet à la fin. Avec ``depuis=N`` : les
    lignes changées depuis la version N, à tout moment."""
    with _scan_task_lock:
        _purger_analyses()
        task = dict(_scan_tasks.get(task_id) or {})
    if not task:  # inconnue : le serveur a redémarré (ou résultat trop ancien)
        return jsonify({"status": "not_found"}), 404
    reponse = {"status": task["status"]}
    suivi  = task.get("suivi")
    depuis = request.args.get("depuis", type=int)
    result = task.get("result")
    if depuis is not None and suivi:
        reponse.update(suivi.etat(depuis))
    elif task["status"] == "done" and suivi:
        result = {**result, "items": suivi.lignes()}
    if task["status"] == "done":
        reponse["result"] = result
    elif task["status"] == "error":
        reponse["error"] = task["error"]
        if task.get("reglage"):
            reponse["reglage"] = task["reglage"]   # champ à ouvrir (reglages.js)
    return jsonify(reponse)


@bp.route("/api/scan/<task_id>/cancel", methods=["POST"])
def api_scan_cancel(task_id):
    """Arrêt demandé : lu entre les phases, les paquets et pendant les attentes."""
    with _scan_task_lock:
        task = _scan_tasks.get(task_id)
    if not task or task["status"] != "running":
        return jsonify({"ok": False, "error": "not_running"}), 404
    task["cancel"].set()
    return jsonify({"ok": True})


@bp.route("/api/scan/doublons")
def api_scan_doublons():
    """La page doit savoir s'il faut marquer « non vérifié » ce qu'elle remet à envoyer."""
    return jsonify({"coupes": doublons_coupes()})


@bp.route("/api/scan/tmdb", methods=["POST"])
def api_check_tmdb():
    """Re-run TMDB enrichment on provided items (from a previous scan).

    Existing tmdb_id values are preserved unless force=true is passed.
    When force=true:
      - All tmdb_id/tmdb_title are cleared and a fresh name-search runs.
      - For items that come back with no match but had a prior tmdb_id,
        that ID is preserved and a direct /movie|tv/{id} lookup is done
        to populate tmdb_title and tmdb_year.
    """
    from core.tmdb_search import tmdb_lookup_by_id
    d     = request.json or {}
    items = d.get("items", [])
    force = bool(d.get("force", False))
    if not items:
        return jsonify({"items": []})

    # Locked items: user manually set the tmdb_id — skip name-search, enrich by ID only.
    # Non-locked items: normal flow (clear + name-search + ID fallback).
    saved_ids:   dict = {}   # non-locked items that had an ID before clearing
    locked_ids:  dict = {}   # items with tmdb_id_locked=true

    # Une collection n'a pas de numéro : chacun de ses films a le sien
    for it in items:
        if it.get("type") == "collection":
            for cle in ("tmdb_id", "tmdb_id_locked", "tmdb_title", "tmdb_year", "tmdb_origin"):
                it.pop(cle, None)

    if force:
        for it in items:
            tid      = it.get("tmdb_id") or 0
            is_locked = bool(it.get("tmdb_id_locked") and tid > 0)
            call_type = _tmdb_call_type(it)
            if is_locked:
                # Keep tmdb_id so enrich_items_with_tmdb skips the name-search;
                # clear stale title/year/origin so we re-fetch them by ID.
                locked_ids[it["id"]] = {"tmdb_id": int(tid), "type": call_type}
                it.pop("tmdb_title",  None)
                it.pop("tmdb_year",   None)
                it.pop("tmdb_origin", None)
            else:
                if tid:
                    saved_ids[it["id"]] = {"tmdb_id": int(tid), "type": call_type}
                it.pop("tmdb_id",     None)
                it.pop("tmdb_retenu", None)
                it.pop("tmdb_title",  None)
                it.pop("tmdb_year",   None)
                it.pop("tmdb_origin", None)

    vt = tags_d_analyse()
    try:
        socketio.emit("scan_progress", {"phase": "tmdb", "done": 0, "total": 0})
        items = enrich_items_with_tmdb(items, socketio=socketio, valid_tags=vt)

        # For non-locked items the name-search missed, look up by saved ID.
        if saved_ids:
            for it in items:
                if (it.get("tmdb_id") or 0) == 0:
                    saved = saved_ids.get(it.get("id", ""))
                    if saved:
                        result = tmdb_lookup_by_id(saved["tmdb_id"], saved["type"])
                        if result:
                            it["tmdb_id"]     = result["tmdb_id"]
                            it["tmdb_title"]  = result.get("tmdb_title", "")
                            if result.get("tmdb_year"):
                                it["tmdb_year"]   = result["tmdb_year"]
                            if result.get("tmdb_origin"):
                                it["tmdb_origin"] = result["tmdb_origin"]
                            apply_documentary_tag(it, result, vt)
                        else:
                            it["tmdb_id"] = saved["tmdb_id"]

        # For locked items: enrich_items_with_tmdb skipped them (tmdb_id already set).
        # Do an ID lookup to get fresh title / year / origin for the user's chosen ID.
        from core.scanner import _parse_season_from_text
        for it in items:
            locked = locked_ids.get(it.get("id", ""))
            if not locked:
                continue
            result = tmdb_lookup_by_id(locked["tmdb_id"], locked["type"])
            if result:
                it["tmdb_id"]     = locked["tmdb_id"]          # always keep user's ID
                it["tmdb_title"]  = result.get("tmdb_title", "")
                if result.get("tmdb_year"):
                    it["tmdb_year"]   = result["tmdb_year"]
                if result.get("tmdb_origin"):
                    it["tmdb_origin"] = result["tmdb_origin"]
                apply_documentary_tag(it, result, vt)
            # If season_num wasn't detected at scan time, try text-based extraction now
            if not it.get("season_num"):
                s = _parse_season_from_text(it.get("name", ""))
                if s is not None:
                    it["season_num"] = s

        # Fill tmdb_origin for items that have a tmdb_id but no origin yet.
        needs_origin = [
            it for it in items
            if (it.get("tmdb_id") or 0) and not (it.get("tmdb_origin") or "")
        ]
        for it in needs_origin:
            result = tmdb_lookup_by_id(int(it["tmdb_id"]), it.get("type", "file"))
            if result and result.get("tmdb_origin"):
                it["tmdb_origin"] = result["tmdb_origin"]

        return jsonify({"items": items})
    except Exception as exc:
        _log.exception("api_check_tmdb: unexpected error — %s", exc)
        return jsonify({"error": f"Erreur interne : {type(exc).__name__}"}), 500
    finally:
        socketio.emit("scan_progress", {"phase": "done"})


@bp.route("/api/scan/recheck-tmdb-dup", methods=["POST"])
def api_recheck_tmdb_dup():
    """Re-run Phase 4 only (TMDB-ID duplicate detection) on provided items.

    Called after the user updates a TMDB ID and clicks btn-recheck-tmdb.
    Stale Phase 4 results are reset before re-running so the slate is clean.
    """
    d     = request.json or {}
    items = d.get("items", [])
    if not items:
        return jsonify({"items": []})
    try:
        socketio.emit("scan_progress", {"phase": "duplicates"})
        items = apply_phase4_checks(items)
        return jsonify({"items": items})
    except Exception as exc:
        _log.exception("api_recheck_tmdb_dup: %s", exc)
        return jsonify({"error": f"Erreur interne : {type(exc).__name__}"}), 500
    finally:
        socketio.emit("scan_progress", {"phase": "done"})


@bp.route("/api/scan/duplicates", methods=["POST"])
def api_check_duplicates():
    """Re-run duplicate check on provided items, en tâche de fond suivie comme une analyse."""
    d     = request.json or {}
    items = d.get("items", [])
    if not items:
        return jsonify({"items": []})
    # Rien à finir : l'utilisateur veut un vrai nouveau contrôle
    if not any(i.get("dup_non_verifie") for i in items):
        vider_memoire()
    suivi = Suivi()
    suivi.publier(items)
    depart = suivi.version   # la page a déjà ces lignes

    def travail(task_id, cancel_ev):
        vt = tags_d_analyse()

        def enrichir(paquet, rythme):
            # Lignes d'une analyse interrompue : la recherche TMDB n'a peut-être pas eu lieu
            # « tmdb_modifie » : ID saisi (ou vidé) à la main, on n'en cherche pas un autre
            enrich_items_with_tmdb([i for i in paquet
                                    if i.get("dup_non_verifie") and not i.get("tmdb_modifie")],
                                   valid_tags=vt, rythme=rythme)
            return paquet

        fin = verifier(suivi, cancel_ev, apply_duplicate_checks, enrichir)
        return None if fin == "annule" else _resultat(suivi, fin)

    return jsonify({"task_id": _lancer_tache(travail, suivi), "n": depart})


@bp.route("/api/jobs")
def api_list_jobs():
    with _jobs_lock:
        return jsonify([j.to_dict() for j in _jobs.values()])


def _releases_montrees(item: dict) -> list:
    """Numéros des releases que montrait la ligne confirmée : la CLI les laisse passer."""
    info = item.get("duplicate")
    if item.get("status") not in ("duplicate", "duplicate_ask") or not isinstance(info, dict):
        return []
    return sorted({str(m["tracker_id"]) for m in [info, *(info.get("matches") or [])]
                   if isinstance(m, dict) and m.get("tracker_id")})


def _numero_confirme(valeur, nom: str) -> "dict | None":
    """Le numéro que la page envoie pour un film (sûr ou confirmé), s'il est utilisable."""
    if not isinstance(valeur, dict):
        return None
    numero, genre = valeur.get("id"), valeur.get("genre")
    # Un numéro de film ne vaut pas pour un nom devenu épisode, et inversement
    if type(numero) is not int or numero <= 0 or genre != _genre_du_nom(nom):
        return None
    return {"id": numero, "genre": genre, "origine": str(valeur.get("origine") or ""),
            "saisi": valeur.get("saisi") is True}


def a_envoyer(lignes: list, sans_numero: list):
    """Ce que demandent les lignes du tableau : (élément d'un job, identifiant de sa ligne).

    Un film de collection sans numéro TMDB va dans ``sans_numero``."""
    for item in lignes:
        # "duplicate" accepted too: the user can force a false-positive upload
        # (explicit checkbox + confirmation on the frontend).
        if item.get("status") not in ("pending", "duplicate_ask", "duplicate"):
            continue
        # Recalculé ici : gardé avec le job pour la relance et la file restaurée
        item = {**item, "doublons_confirmes": _releases_montrees(item),
                "episode_1": episode_1_voulu()}
        item.pop("auto", None)      # marque réservée à l'envoi automatique

        if item.get("type") == "collection":
            # Expand collection: one job per video file in the collection
            noms = item.get("film_names") or {}     # chaque film a son propre nom
            numeros = item.get("film_tmdb")         # et son propre numéro TMDB
            numeros = numeros if isinstance(numeros, dict) else {}
            for file_path in (item.get("files") or []):
                film = _numero_confirme(numeros.get(file_path),
                                        noms.get(file_path) or Path(file_path).name)
                if film is None:    # jamais de job sans numéro : « force » n'y change rien
                    sans_numero.append({"id": item.get("id"), "nom": Path(file_path).name,
                                        "chemin": file_path})
                    continue
                yield film_en_job(item, file_path, film, noms.get(file_path, "")), item.get("id")
        else:
            # L'identifiant nomme aussi des fichiers : forme stricte exigée
            identifiant = item.get("id")
            if not isinstance(identifiant, str) or not _ID_RE.fullmatch(identifiant):
                item = {**item, "id": str(uuid.uuid4())}
            yield item, identifiant


@bp.route("/api/jobs", methods=["POST"])
def api_create_jobs():
    d       = request.json or {}
    cfg     = load_web_config()
    u3d_bin = str(VENV_BIN) if VENV_BIN.exists() else "unit3dup"
    confirm = cfg.get("confirm_mode", False)
    force   = d.get("force") is True
    created, a_confirmer, sans_numero, en_cours = [], [], [], []

    def creer(item, id_page):
        job = Job(item, u3d_bin, confirm)
        raison = ajouter_job(job, force=force)
        if raison:  # pas créé : la page demande confirmation puis renvoie avec « force »
            # déjà en file ou en cours : « force » n'y change rien
            (en_cours if raison == EN_COURS else a_confirmer).append(
                {"id": id_page, "nom": item.get("name", ""), "chemin": item["path"], "raison": raison})
        else:
            created.append(job.to_dict())

    for item, id_page in a_envoyer(d.get("items", []), sans_numero):
        creer(item, id_page)
    if created:
        socketio.emit("job_list", created)
    return jsonify({"created": created, "a_confirmer": a_confirmer, "sans_numero": sans_numero,
                    "en_cours": en_cours})


@bp.route("/api/jobs/<jid>", methods=["DELETE"])
def api_cancel_job(jid):
    with _jobs_lock:
        job = _jobs.get(jid)
    if not job:
        abort(404)
    job.cancel()
    return jsonify({"ok": True})


@bp.route("/api/jobs/<jid>/input", methods=["POST"])
def api_job_input(jid):
    with _jobs_lock:
        job = _jobs.get(jid)
    if not job:
        return jsonify({"ok": False, "error": "job_not_found"}), 404
    d = request.json or {}
    ok, reason = job.send_stdin(d.get("text", ""), saisi=d.get("saisi") is True)
    if not ok:
        return jsonify({"ok": False, "error": reason}), 409
    return jsonify({"ok": True})


@bp.route("/api/jobs/reorder", methods=["POST"])
def api_reorder_jobs():
    ids = (request.json or {}).get("ids", [])
    with _queue_cv:
        pending_set = set(_job_queue)
        reordered   = [jid for jid in ids if jid in pending_set]
        remaining   = [jid for jid in _job_queue if jid not in set(reordered)]
        _job_queue[:] = reordered + remaining
    return jsonify({"ok": True})


_NOM_MAX = 255      # longueur d'un nom saisi à la relance
# Ce que la fenêtre des noms lit d'un élément
_CHAMPS_FENETRE = ("name", "path", "type", "tag", "tmdb_id", "tmdb_origin", "tmdb_year",
                   "season_num", "episode_num", "episode_upload", "episode_1")


def _renommable(job) -> bool:
    """Refusé sans rien d'envoyé, et un seul nom : il peut être corrigé à la relance."""
    return (job.status in ("error", "cancelled") and job.outcome == "refuse" and not job.envoi
            and job.item.get("type") in ("file", "season")
            and not job.item.get("sub_custom_names")
            and not ancienne_collection(job.item)
            and len(chemins_envoyes(job.item)) == 1)   # un pack avec son S01E01 en a deux


def _nom_possible(item: dict, nom: str, confirme: bool) -> bool:
    """Faux pour ce que la fenêtre ne laisse pas partir : « plusieurs », « numero », ou un
    film de collection devenu épisode (et inversement)."""
    if item.get("tmdb_genre") and item["tmdb_genre"] != _genre_du_nom(nom):
        return False
    try:
        charger_cli()
        from unit3dup.release_normalizer import A_LA_MAIN_CODES, release_doubts
    except (ImportError, RuntimeError) as exc:
        _log.warning("release_normalizer unavailable: %s", exc)
        return False
    film = (item["type"] == "file" and bool(item.get("tmdb_id"))
            and _tmdb_call_type(item) == "file")
    return not any(d in A_LA_MAIN_CODES
                   for path in {item["path"], chemins_envoyes(item)[0]}
                   for d in release_doubts(nom, path, film, confirme))


@bp.route("/api/jobs/<jid>/retry")
def api_retry_info(jid):
    """De quoi rouvrir la fenêtre des noms ; ``item`` nul : relance simple."""
    with _jobs_lock:
        old = _jobs.get(jid)
    if not old or not _renommable(old):
        return jsonify({"item": None})
    envoye = next((r["fiche"]["nom_envoye"] for r in old.releases
                   if r.get("fiche", {}).get("nom_envoye")), "")
    item = {c: old.item[c] for c in _CHAMPS_FENETRE if c in old.item}
    return jsonify({"item": {**item, "id": jid},
                    "nom": envoye or old.item.get("custom_name") or ""})


@bp.route("/api/jobs/<jid>/retry", methods=["POST"])
def api_retry_job(jid):
    with _jobs_lock:
        old = _jobs.get(jid)
    if not old or old.status not in ("error", "cancelled"):
        return jsonify({"ok": False, "error": "not_terminal"}), 409
    if ancienne_collection(old.item):   # la CLI devinerait le numéro
        return jsonify({"ok": False, "error": "sans_numero"}), 409
    demande = request.get_json(silent=True) or {}
    force   = demande.get("force") is True
    cfg     = load_web_config()
    u3d_bin = str(VENV_BIN) if VENV_BIN.exists() else "unit3dup"
    confirm = cfg.get("confirm_mode", False)
    item = {**old.item, "id": str(uuid.uuid4()), "status": "pending"}
    item.pop("auto", None)          # relancé à la main
    if "custom_name" in demande:    # nom corrigé dans la fenêtre des noms
        nom = demande["custom_name"]
        nom = nom.strip() if isinstance(nom, str) else ""
        confirmes = demande.get("noms_confirmes")
        confirme = ((isinstance(confirmes, list) and nom in confirmes)
                    or nom in (old.item.get("noms_confirmes") or []))
        if not (nom and len(nom) <= _NOM_MAX and nom.isprintable()
                and _renommable(old) and _nom_possible(old.item, nom, confirme)):
            return jsonify({"ok": False, "error": "nom_refuse"}), 409
        item.update(custom_name=nom, noms_confirmes=[nom] if confirme else [])
        # Corrigé en série : le numéro TMDB trouvé comme film ne vaut plus
        ancien = old.item.get("custom_name") or old.item.get("name", "")
        if (item["type"] == "file" and item.get("season_num") is None
                and item.get("episode_num") is None
                and _genre_du_nom(nom) == "tv" and _genre_du_nom(ancien) == "movie"):
            item.update(tmdb_id=0, tmdb_origin="")
    job = Job(item, u3d_bin, confirm)
    # Un envoi est parti, ou a pu partir : seulement sur demande explicite
    raison = ("Peut déjà être en ligne : vérifie sur le tracker avant de relancer."
              if old.envoi and not force else ajouter_job(job, force=force, sauf=old))
    if raison == EN_COURS:
        return jsonify({"ok": False, "error": "en_cours", "reason": raison}), 409
    if raison:
        return jsonify({"ok": False, "error": "force_requise", "reason": raison}), 409
    socketio.emit("job_list", [job.to_dict()])
    return jsonify({"created": job.to_dict()})


@bp.route("/api/jobs/skip-duplicates", methods=["POST"])
def api_skip_duplicates():
    """Save ignored duplicate / duplicate_ask items to history so they don't re-appear at next scan.

    Accepts items with status "duplicate" (auto-skipped) or "duplicate_ask" (user-ignored).
    Both are written with status="duplicate" and source="ignored_duplicate".
    """
    from core.db import db_upsert_history_paths
    items = (request.json or {}).get("items", [])
    now   = datetime.now().isoformat()
    saved = 0
    for item in items:
        if item.get("status") not in ("duplicate", "duplicate_ask"):
            continue
        path = item.get("path", "")
        if not path:
            continue
        paths = [path] + [s for s in item.get("seasons", []) if s]
        db_upsert_history_paths(paths, {
            "type":         item.get("type", ""),
            "tag":          item.get("tag", ""),
            "processed_at": now,
            "status":       "duplicate",
            "job_id":       None,
            "source":       "ignored_duplicate",
            "tracker_id":   None,
        })
        saved += len(paths)
    return jsonify({"saved": saved})


@bp.route("/api/jobs/ignore-selected", methods=["POST"])
def api_ignore_selected():
    """Save any selected scan items to history so they don't re-appear at next scan."""
    from core.db import db_upsert_history_paths
    items = (request.json or {}).get("items", [])
    now   = datetime.now().isoformat()
    saved = 0
    for item in items:
        path = item.get("path", "")
        if not path:
            continue
        paths = [path] + [s for s in item.get("seasons", []) if s]
        db_upsert_history_paths(paths, {
            "type":         item.get("type", ""),
            "tag":          item.get("tag", ""),
            "processed_at": now,
            "status":       "ignored",
            "job_id":       None,
            "source":       "ignored",
            "tracker_id":   None,
        })
        saved += len(paths)
    return jsonify({"saved": saved})


_VIDEO_EXTS = frozenset({".mkv", ".mp4", ".avi", ".m2ts", ".ts"})


def _find_video_file(item: dict) -> "Path | None":
    """Return the video file to run MediaInfo on for a given scan item.

    For file items, returns the path directly if it is a video file.
    For pack items (season/integrale/collection), returns the largest video
    file inside the folder (representative sample for the pack), ignoring
    bonus/sample sub-folders unless there is nothing else.
    """
    raw_path = item.get("path", "")
    if not raw_path:
        return None
    p = Path(raw_path)
    # Direct video file
    if p.is_file() and p.suffix.lower() in _VIDEO_EXTS:
        return p
    # Folder (episode folder, movie folder, season pack, integrale…):
    # pick the largest video file inside (the .mkv is always larger than the .nfo).
    if p.is_dir():
        candidates = [f for f in p.rglob("*") if f.is_file() and f.suffix.lower() in _VIDEO_EXTS]
        candidates = [f for f in candidates if not in_aux_dir(f, p)] or candidates
        return max(candidates, key=lambda f: f.stat().st_size) if candidates else None
    return None


def _get_mediainfo(item: dict) -> "tuple[str | None, bool]":
    """Return (mediainfo_text, is_silent) using the same MediaFile class as the CLI.

    Mirrors UploadBot.normalize_release_name() in unit3dup/upload.py.
    Returns (None, False) when MediaInfo is unavailable or the file is missing.
    """
    video_file = _find_video_file(item)
    if not video_file:
        return None, False
    try:
        charger_cli()
        from common.mediainfo import MediaFile
        mf = MediaFile(str(video_file))
        return mf.info or None, mf.is_silent
    except Exception as exc:
        _log.warning("MediaFile failed for %s: %s", video_file, exc)
        return None, False


# Detects SXX season number anywhere inside a directory/file name.
# Negative lookbehind: not preceded by a letter.
# Negative lookahead: not followed by a digit or 'E' (avoids matching SxxEyy).
_SEASON_IN_DIR_RE = re.compile(r'(?<![A-Za-z])S(\d{1,2})(?![0-9E])', re.IGNORECASE)
_VIDEO_EXTS_NORM  = {'.mkv', '.avi', '.mp4', '.mov', '.ts', '.m2ts', '.wmv', '.flv'}
_YEAR_TOKEN_RE    = re.compile(r'\.\((?:19|20)\d{2}\)')


def _strip_year_token(src: str) -> str:
    """Remove .(YYYY) tokens from a dot-separated release name.

    Used so the normalizer falls through to tv_year instead of using the
    per-season year embedded in the folder name (e.g. S02 (2018)).
    """
    result = _YEAR_TOKEN_RE.sub('.', src)
    return re.sub(r'\.{2,}', '.', result).strip('.')


def _scan_season_dirs(path: str) -> list[tuple[int, str]]:
    """Return sorted [(season_num, dir_name), …] for season sub-directories."""
    result = []
    try:
        for entry in os.scandir(path):
            if entry.is_dir():
                m = _SEASON_IN_DIR_RE.search(entry.name)
                if m:
                    result.append((int(m.group(1)), entry.name))
    except (PermissionError, OSError):
        pass
    return sorted(result)


def _find_first_video_stem(path: str) -> str | None:
    """Return the stem of the first video file found in *path* (non-recursive)."""
    try:
        for entry in sorted(os.scandir(path), key=lambda e: e.name):
            if entry.is_file() and Path(entry.name).suffix.lower() in _VIDEO_EXTS_NORM:
                return Path(entry.name).stem
    except (PermissionError, OSError):
        pass
    return None


def _tmdb_call_type(item: dict) -> str:
    """Return the TMDB endpoint category to use for this item.

    Delegates to core.tmdb_search._item_search_type which handles the
    episode-file → TV endpoint mapping (TMDB has separate ID spaces for
    movies and TV shows — same integer = different entity on each endpoint).
    """
    from core.tmdb_search import _item_search_type
    return _item_search_type(item)


def _apply_origin_lang_fix(name: str, tmdb_origin: str) -> str:
    """Fix language codes based on TMDB production country.

    VFF → VOF when origin contains FR (France original, not VF dub)
    VFQ → VOQ when origin contains CA (Quebec original)
    """
    if not tmdb_origin or not name:
        return name
    origins = {o.strip().upper() for o in tmdb_origin.split(",")}
    if "FR" in origins:
        name = re.sub(r'(?<![A-Za-z])VFF(?![A-Za-z])', 'VOF', name)
    if "CA" in origins:
        name = re.sub(r'(?<![A-Za-z])VFQ(?![A-Za-z])', 'VOQ', name)
    return name


def _build_sub_items(
    item: dict,
    normalize_fn=None,
    tv_year: int | None = None,
    tmdb_title: str | None = None,
    is_documentary: bool = False,
    films: "dict | None" = None,
    francais: bool = False,
) -> list[dict]:
    """Return sub-upload preview items for integrale, S01 season packs and collections.

    Each sub-item carries:
      ``source_name`` — the CLI release name (folder/file stem with spaces→dots).
                        Used as lookup key in U3D_CUSTOM_NAME_MAP.
      ``name``        — normalised upload name (pre-filled in the editable input).
    """
    from core.scanner import episode_a_part

    item_type  = item.get("type", "")
    item_path  = item.get("path", "")

    def _norm(src: str, pack: bool, real_path: str | None = None, title: str | None = tmdb_title) -> str:
        if normalize_fn:
            try:
                mi_text: str | None = None
                is_silent: bool = False
                if real_path:
                    fake = {"path": real_path, "type": "season" if pack else "file"}
                    mi_text, is_silent = _get_mediainfo(fake)
                return normalize_fn(
                    src,
                    mediainfo_text=mi_text,
                    is_silent=is_silent,
                    torrent_pack=pack,
                    tv_year=tv_year,
                    tmdb_title=title,
                    is_documentary=is_documentary,
                    francais=francais,
                )
            except Exception:
                pass
        return src

    if item_type == "collection":
        # Un film par ligne, avec sa propre fiche ; rien ne vient de celle du dossier
        lignes = []
        for f in (item.get("files") or []):
            film = (films or {}).get(f) or {}
            fiche = "titre" in film
            nom = _IDENTIFIANT_RE.sub("", Path(f).name)
            if normalize_fn:
                try:
                    mi_text, is_silent = _get_mediainfo({"path": f, "type": "file"})
                    nom = normalize_fn(
                        nom, mediainfo_text=mi_text, is_silent=is_silent, torrent_pack=False,
                        tv_year=int(film["annee"]) if fiche and film["annee"] else None,
                        tmdb_title=film.get("titre_anglais"),
                        is_documentary=bool(film.get("doc")),
                        is_film=fiche and film["genre"] == "movie",
                        francais="FR" in film.get("origine", "").upper().split(", "),
                    )
                except Exception as exc:
                    _log.warning("normalize_release_name(%r): %s", nom, exc)
            lignes.append({
                "type":   "film",
                "label":  Path(f).name,
                "path":   f,
                "source": f,
                "name":   _apply_origin_lang_fix(nom, film.get("origine", "")),
                "fiche_film": fiche and film["genre"] == "movie",
                "film":   film,
            })
        return lignes

    sub_items = []
    if item_type == "integrale":
        season_dirs = _scan_season_dirs(item_path) if item_path else []
        # Les saisons que le job enverra, même sans « S01 » dans leur nom
        listed = {name for _, name in season_dirs}
        season_dirs += [(None, os.path.basename(d)) for d in item.get("seasons") or []
                        if os.path.basename(d) not in listed]
        for sn, dir_name in season_dirs:
            src          = dir_name.replace(" ", ".")
            season_dir   = os.path.join(item_path, dir_name)
            # Strip the per-season year so the normalizer falls through to tv_year
            # (series premiere year) instead of e.g. 2018 for S02.
            src_norm = _strip_year_token(src)
            sub_items.append({
                "type":        "season",
                "label":       dir_name if sn is None else f"Saison {sn}",
                "source_name": src,       # original key for CLI U3D_CUSTOM_NAME_MAP lookup
                "source":      season_dir,
                "name":        _norm(src_norm, pack=True, real_path=season_dir),
            })

    # L'épisode envoyé à part : celui que le job choisira (un épisode seul n'en a pas)
    if item_type == "integrale" or (item_type == "season" and item.get("episode_num") is None):
        ep_file = episode_a_part(item)
        if ep_file:
            ep_src = Path(ep_file).stem.replace(" ", ".")
            sub_items.append({
                "type":        "episode",
                "label":       "S01E01",
                "source_name": ep_src,
                "source":      ep_file,
                "name":        _norm(ep_src, pack=False, real_path=ep_file),
            })
    return sub_items


def _doubts(name: str, *paths: str, fiche_film: bool = False) -> list[str]:
    """Doutes d'un nom de la fenêtre : ceux de la CLI (``release_doubts``), plus ce qu'elle
    refusera et qui est à corriger : « source » (aucun type lisible) et « supports » (deux)."""
    from common.trackers.trackers import TRACKData
    from unit3dup.release_normalizer import release_doubts

    found = [d for path in paths for d in release_doubts(name, path, fiche_film)]
    tracker = TRACKData.load_from_module("gemini")
    if len(tracker.video_supports(name)) > 1:
        found.append("supports")
    elif tracker.video_type(name) is None:
        found.append("source")
    return list(dict.fromkeys(found))


def _source_folders() -> list[str]:
    """Dossier source et favoris : jamais pris pour des dossiers de série."""
    config = load_web_config()
    return [config.get("source_folder") or "", *(config.get("source_folder_bookmarks") or [])]


@bp.route("/api/normalize", methods=["POST"])
def api_normalize_names():
    """Return the normalized upload name for each submitted item.

    Each item must have at least ``id`` and ``name``.  The normalizer is
    called with ``torrent_pack=True`` for season / integrale / collection
    types so that the ``COMPLETE`` suffix is handled correctly.
    MediaInfo is run on the actual video file when available to improve
    codec, language and audio detection.

    Response: ``{"items": [{"id", "name", "normalized", "doutes", "sub_items"}]}``.
    ``doutes`` : voir ``release_doubts`` ; « echec » si le nom n'a pas pu être calculé.
    """
    items = (request.json or {}).get("items", [])
    try:
        charger_cli()
        from unit3dup.release_normalizer import normalize_release_name, series_folder_name
    except (ImportError, RuntimeError) as exc:
        _log.warning("release_normalizer unavailable: %s", exc)
        # Graceful degradation: return names unchanged
        return jsonify({
            "items": [
                {"id": it.get("id", ""), "name": it.get("name", ""), "normalized": it.get("name", ""),
                 "doutes": ["echec"], "sub_items": []}
                for it in items
            ]
        })

    from core.scanner import episode_a_part
    from core.tmdb_search import get_tmdb_english_title

    result = []
    limite = threading.Event()      # un 429 de TMDB : plus de recherche pour cette demande
    for item in items:
        films = None
        # Une relance montre ce que le job d'origine enverra
        item = {"episode_1": episode_1_voulu(), **item}
        if item.get("type") == "collection":
            # La fiche, l'année, l'origine et le tag du dossier ne valent pour aucun film
            item = {**item, "tmdb_id": 0, "tmdb_year": None, "tmdb_origin": "", "tag": ""}
            films = numeros_des_films(item, limite, normalize_release_name, anglais=True)
        name      = item.get("name", "")
        item_type = item.get("type", "file")
        is_pack   = item_type in ("season", "integrale", "collection")

        if not name:
            result.append({"id": item.get("id", ""), "name": name, "normalized": name,
                           "doutes": ["echec"], "sub_items": []})
            continue

        # Build parent_names context so the normalizer can fill in
        # lang/source/codec/team missing from the release name itself.
        parent_names = None
        raw_path = item.get("path", "")
        if item_type == "file":
            # Episode: use the season/show folder name as context.
            if raw_path:
                parent = Path(raw_path).parent.name
                if parent and parent not in (".", ""):
                    parent_names = [parent]
        elif item_type == "integrale":
            # Integrale folder names are often sparse (e.g. "Show - iNTEGRALE (YYYY)").
            # Use the first season subdirectory name — it carries the full tech spec.
            if raw_path:
                season_dirs = _scan_season_dirs(raw_path)
                if season_dirs:
                    parent_names = [season_dirs[0][1]]  # first season dir name
        elif item_type == "season":
            # Season pack: use the first video file in the folder as context
            # in case the folder name itself is sparse.
            if raw_path:
                stem = _find_first_video_stem(raw_path)
                if stem:
                    parent_names = [stem]

        mediainfo_text, is_silent = _get_mediainfo(item)

        tmdb_year_raw = item.get("tmdb_year")
        tv_year = int(tmdb_year_raw) if tmdb_year_raw and str(tmdb_year_raw).isdigit() else None

        # International title: use English TMDB title unless the film is from France.
        # "Film français" = primary production country is FR → keep French extracted title.
        # Use _tmdb_call_type so episode files target /tv/ before /movie/ — TMDB
        # maintains separate ID spaces and the same integer can be a different entity.
        tmdb_origin    = item.get("tmdb_origin", "") or ""
        tmdb_id_raw    = item.get("tmdb_id") or 0
        tmdb_call_type = _tmdb_call_type(item)

        # When tmdb_origin is missing (manually edited ID — client clears stale origin),
        # fetch it from TMDB so that is_french and VFF→VOF corrections are accurate.
        if tmdb_id_raw and not tmdb_origin:
            from core.tmdb_search import tmdb_lookup_by_id as _lu_fn
            try:
                _lu = _lu_fn(int(tmdb_id_raw), tmdb_call_type)
                if _lu and _lu.get("tmdb_origin"):
                    tmdb_origin = _lu["tmdb_origin"]
            except Exception as exc:
                _log.debug("origin lookup tmdb_id=%s: %s", tmdb_id_raw, exc)

        origins   = {o.strip().upper() for o in tmdb_origin.split(",") if o.strip()} if tmdb_origin else set()
        is_french = "FR" in origins   # film from France → keep French title
        eng_title: str | None = None
        if tmdb_id_raw and not is_french:
            try:
                eng_title = get_tmdb_english_title(int(tmdb_id_raw), tmdb_call_type)
            except Exception as exc:
                _log.debug("get_tmdb_english_title(%s): %s", tmdb_id_raw, exc)

        is_doc = (item.get("tag") or "").upper() == "DOC"
        series_folder = None
        if item_type == "season" and item.get("episode_num") is None and raw_path:
            series_folder = series_folder_name(raw_path, _source_folders())
        # TMDB l'a trouvé comme film : un nombre du titre ne s'ajoute pas après son titre
        film = item_type == "file" and bool(tmdb_id_raw) and tmdb_call_type == "file"
        echec = False
        try:
            normalized = normalize_release_name(
                name,
                mediainfo_text=mediainfo_text,
                is_silent=is_silent,
                torrent_pack=is_pack,
                parent_names=parent_names,
                tv_year=tv_year,
                tmdb_title=eng_title,
                is_documentary=is_doc,
                series_folder=series_folder,
                is_film=film,
                francais=is_french,
            )
        except Exception as exc:
            _log.warning("normalize_release_name(%r): %s", name, exc)
            normalized, echec = name, True
        normalized = _apply_origin_lang_fix(normalized, tmdb_origin)
        sub_items  = _build_sub_items(
            item,
            normalize_fn=normalize_release_name,
            tv_year=tv_year,
            tmdb_title=eng_title,
            is_documentary=is_doc,
            films=films,
            francais=is_french,
        )
        for sub in sub_items:
            sub["name"] = _apply_origin_lang_fix(sub["name"], tmdb_origin)
            sub["doutes"] = _doubts(sub["name"], sub.pop("source"),
                                    fiche_film=sub.pop("fiche_film", False))
        if item_type == "collection":
            doutes = []      # seuls les noms des films partent
        else:
            paths = [raw_path]
            if item_type == "season" and item.get("episode_num") is not None:
                # La CLI reçoit la vidéo du dossier : ses doutes comptent aussi
                paths.append(episode_a_part(item) or raw_path)
            doutes = ["echec"] if echec else _doubts(normalized, *paths, fiche_film=film)
        result.append({"id": item.get("id", ""), "name": name, "normalized": normalized,
                       "doutes": doutes, "sub_items": sub_items})

    return jsonify({"items": result})


@bp.route("/api/jobs/clear", methods=["POST"])
def api_clear_jobs():
    with _jobs_lock:
        done = [jid for jid, j in _jobs.items() if j.status in ("done", "error", "cancelled")]
        for jid in done:
            del _jobs[jid]
    socketio.emit("jobs_cleared", {"ids": done})
    return jsonify({"cleared": len(done), "ids": done})


# ── Scan cache (server-side) ───────────────────────────────────────────────────

@bp.route("/api/scan/cache", methods=["GET"])
def api_scan_cache_get_ep():
    folder = request.args.get("folder", "").strip()
    if not folder:
        return jsonify({"items": None})
    items = db_scan_cache_get(folder)
    return jsonify({"items": items})


@bp.route("/api/scan/cache", methods=["POST"])
def api_scan_cache_set_ep():
    d      = request.json or {}
    folder = d.get("folder", "").strip()
    items  = d.get("items", [])
    action = d.get("action", "set")
    if not folder:
        return jsonify({"ok": False, "error": "folder required"}), 400
    if action == "clear":
        db_scan_cache_clear(folder)
    else:
        db_scan_cache_set(folder, items)
    return jsonify({"ok": True})
