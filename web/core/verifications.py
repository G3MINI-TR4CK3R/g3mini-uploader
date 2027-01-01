"""Envois incertains : les revérifier sur le tracker, sans jamais rien renvoyer.

Une ligne (table ``verifications``) par release incertaine d'un job, sous son
chemin de l'historique. Un seul fil, une vérification à la fois, sans place de
job : il lance ``unit3dup -verifier`` avec une fiche sans secret et lit son
journal. Les dates sont en base : elles survivent au redémarrage, et un retard
ne donne qu'une vérification.
"""
import json
import logging
import os
import subprocess
import threading
import time
from datetime import datetime
from types import SimpleNamespace

from core import conf, db, numeros, refus, resultats
from extensions import socketio
from shared import _jobs, _jobs_lock

_log = logging.getLogger("core.verifications")

# Attente avant chaque vérification. Le tracker garde une recherche vide quelques
# minutes : jamais la même avant 7 minutes.
DELAIS = (7 * 60, 15 * 60, 30 * 60, 3600, 3 * 3600, 12 * 3600)
REPORTS_429 = 6        # au-delà, un « trop de requêtes » compte comme une vérification
REPORT_JOB = 60        # un job occupe le chemin
ENTRE_DEUX = 60        # bouton « Vérifier maintenant »
DELAI_MAX = 300        # durée d'une vérification
REGARD = 1             # lecture du journal d'une CLI suivie
PERIODE = 10
_ABANDON = f"pas retrouvée après {len(DELAIS)} vérifications : regarde sur le tracker"

_une_a_la_fois = threading.Lock()
_reveil = threading.Event()
_en_cours: set = set()
_ETAT_429 = "verifications_429"  # app_state : la date survit au redémarrage
_limite_annoncee = 0.0


def _identifiant(path: str) -> str:
    return f"verification:{path}"


def pas_avant() -> float:
    """Après un 429, aucune vérification avant cette date."""
    return db.db_state_get(_ETAT_429).get("pas_avant", 0)


def patienter(maintenant: float, attendre: int) -> None:
    if attendre > 0:
        db.db_state_set(_ETAT_429, {"pas_avant": max(pas_avant(), maintenant + attendre)})


# ── Lignes ────────────────────────────────────────────────────────────────────

def ajouter(job, chemins: list) -> None:
    """Après la conclusion d'un job : ``chemins`` sont ses lignes d'historique."""
    connus = {os.path.abspath(c): c for c in chemins}
    par_chemin: dict = {}
    for release in job.releases:
        path = connus.get(release["path"]) or connus.get(job.runs.get(release["run"]))
        if path:
            par_chemin.setdefault(path, []).append(release)
    for path, releases in par_chemin.items():
        choisie = next((r for r in releases if r["outcome"] == "incertain" and r.get("fiche")), None)
        if choisie is None or job.resultat_du_chemin(path)[0] != "incertain":
            continue
        autres = [r["outcome"] for r in releases if r is not choisie]
        attendre = choisie.get("attendre", 0)
        patienter(time.time(), attendre)
        db.db_verification_ajouter(path, job.id, {
            "fiche": {**choisie["fiche"], "chemin": choisie["path"],
                      "display_name": choisie["display_name"], "tmdb_id": choisie["tmdb_id"]},
            "run": choisie["run"], "nom": choisie["name"],
            "autres": min(autres, key=resultats.PRIORITE.index) if autres else None,
            "item": {**{k: job.item.get(k, "") for k in ("name", "path", "type", "tag", "_retry_count")},
                     # De quoi retenir un numéro saisi, si l'envoi se révèle accepté
                     **{k: job.item[k] for k in ("tmdb_saisi", "tmdb_genre", "custom_name",
                                                 "season_num", "episode_num") if k in job.item}},
            "annule": job.status == "cancelled", "interrompu": job.interrompu,
            "started_at": job.started_at, "ended_at": job.ended_at,
        }, time.time() + max(DELAIS[0], attendre) if choisie.get("a_reverifier", True) else None)


def _etat(ligne: dict) -> dict:
    prochaine, demandee, limite = ligne["prochaine"], ligne["demandee"], pas_avant()
    if limite > time.time():  # rien ne part avant : ni l'échéance, ni la demande du bouton
        if demandee is not None:
            prochaine, demandee = limite, None
        elif prochaine is not None:
            prochaine = max(prochaine, limite)
    return {
        "path": ligne["path"], "name": ligne["data"]["nom"], "prochaine": prochaine,
        "numero": min(ligne["tentatives"] + 1, len(DELAIS)), "max": len(DELAIS),
        "en_cours": demandee is not None or ligne["path"] in _en_cours,
    }


def etats_du_job(job_id: str) -> list:
    return [_etat(ligne) for ligne in db.db_verifications(job_id=job_id)]


def etats(rows: list) -> dict:
    """{chemin: état} pour les lignes d'historique affichées qui attendent encore."""
    attentes = {(r["path"], r.get("job_id")) for r in rows if r.get("outcome") == "incertain"}
    return {ligne["path"]: _etat(ligne)
            for ligne in db.db_verifications(chemins=[path for path, _ in attentes])
            if (ligne["path"], ligne["job_id"]) in attentes}


def _job_actif(path: str, ligne: dict) -> bool:
    cibles = {os.path.abspath(path), ligne["data"]["fiche"]["chemin"]}
    with _jobs_lock:
        return any(j.status in ("pending", "running") and j.chemins & cibles
                   for j in _jobs.values())


def demander(path: str) -> "str | None":
    """« Vérifier maintenant » : rend la raison d'un refus, sinon ``None``."""
    lignes = db.db_verifications(chemins=[path])
    if not lignes:
        return "absente"
    ligne, maintenant = lignes[0], time.time()
    if maintenant < pas_avant():
        return "limite"
    if path in _en_cours or ligne["demandee"] is not None:
        return "en_cours"
    if ligne["derniere"] and maintenant - ligne["derniere"] < ENTRE_DEUX:
        return "trop_tot"
    if _job_actif(path, ligne):
        return "job"
    if not db.db_verification_demander(path, maintenant):
        return "en_cours"  # double clic
    _annoncer(ligne["job_id"])
    _reveil.set()
    return None


# ── Une vérification ──────────────────────────────────────────────────────────

def lancer_cli(identifiant: str, option: str, fiche: dict, *, delai: "float | None" = None,
               sans_progres: "float | None" = None, suivre=None) -> "dict | None":
    """Lance la CLI sur une fiche et rend la release de son journal (``None`` : rien de noté).

    Arrêtée après ``delai`` secondes, ou ``sans_progres`` secondes sans nouvelle ligne
    au journal. ``suivre(release)`` reçoit l'état pendant l'exécution.
    """
    from core.job import _arreter

    resultats.effacer(identifiant)
    fichier = resultats.chemin(identifiant, ".fiche")
    try:
        with open(os.open(fichier, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as sortie:
            json.dump(fiche, sortie)
        proc = subprocess.Popen(
            [str(conf.VENV_BIN) if conf.VENV_BIN.exists() else "unit3dup",
             option, str(fichier)],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            preexec_fn=os.setsid, close_fds=True,
            env={**os.environ, "U3D_RESULT_FILE": str(resultats.chemin(identifiant)),
                 "U3D_RESULT_RUN": "0"},
        )
        resultats.noter_processus(identifiant, proc.pid)
        debut = avance = time.monotonic()
        taille, regard = 0, debut
        while proc.poll() is None:
            maintenant = time.monotonic()
            if (suivre or sans_progres) and maintenant - regard >= REGARD:
                regard = maintenant
                try:
                    lue = resultats.chemin(identifiant).stat().st_size
                except OSError:
                    lue = 0
                if lue != taille:
                    taille, avance = lue, maintenant
                    releases = resultats.lire(identifiant)
                    if suivre and releases:
                        suivre(releases[0])
            if ((delai and maintenant - debut > delai)
                    or (sans_progres and maintenant - avance > sans_progres)):
                _log.warning("CLI %s trop longue, arrêtée", option)
                _arreter(proc)
                proc.wait()
                break
            time.sleep(0.1)  # pas de wait(timeout) : eventlet
        releases = resultats.lire(identifiant)
        return releases[0] if releases else None
    except OSError as exc:
        _log.warning("CLI %s impossible à lancer : %s", option, type(exc).__name__)
        return None
    finally:
        resultats.effacer(identifiant)
        fichier.unlink(missing_ok=True)


def _lancer(path: str, fiche: dict) -> "dict | None":
    return lancer_cli(_identifiant(path), "-verifier", fiche, delai=DELAI_MAX)


# ── Une vérification ──────────────────────────────────────────────────────────

def executer_une(maintenant: "float | None" = None) -> bool:
    """La vérification due la plus ancienne. Faux : rien à faire."""
    global _limite_annoncee
    with _une_a_la_fois:
        instant = maintenant or time.time()
        limite = pas_avant()
        if instant < limite:
            if limite != _limite_annoncee:  # l'heure affichée change pour tous les jobs
                _limite_annoncee = limite
                for job_id in {ligne["job_id"] for ligne in db.db_verifications()}:
                    _annoncer(job_id)
            return False
        lignes = db.db_verifications(dues=instant)
        if not lignes:
            return False
        ligne = lignes[0]
        path, job_id = ligne["path"], ligne["job_id"]
        if not db.db_verification_utile(path, job_id):
            db.db_verification_supprimer(path, job_id)
        elif _job_actif(path, ligne):
            # Les deux échéances dues reculent, sinon la ligne resterait due en boucle
            plus_tard, champs = instant + REPORT_JOB, {}
            if ligne["demandee"] is not None:
                champs["demandee"] = max(ligne["demandee"], plus_tard)
            if ligne["prochaine"] is not None and ligne["prochaine"] <= instant:
                champs["prochaine"] = plus_tard
            db.db_verification_maj(path, job_id, **champs)
        else:
            _en_cours.add(path)
            try:
                # Échéance repoussée d'avance : arrêt ou panne en route, pas de rafale
                suite = ligne["prochaine"]
                if suite is not None:
                    suite = max(suite, (maintenant or time.time()) + DELAIS[0])
                db.db_verification_maj(path, job_id, demandee=None, prochaine=suite)
                _annoncer(job_id)
                release = _lancer(path, ligne["data"]["fiche"])
            finally:
                _en_cours.discard(path)
            _appliquer(ligne, release, maintenant or time.time())
        _annoncer(job_id)
        return True


def _appliquer(ligne: dict, release: "dict | None", maintenant: float) -> None:
    path, job_id, data = ligne["path"], ligne["job_id"], ligne["data"]
    # Processus mort avant de conclure : aucune réponse, rien n'est changé
    if release and release["outcome"] not in ("en_seed", "pas_en_seed", "incertain"):
        release = None
    outcome = release["outcome"] if release else "incertain"
    detail = release["detail"] if release else ""
    champs = {"demandee": None, "derniere": maintenant}
    definitif = outcome != "incertain" or bool(release and not release.get("a_reverifier", True))
    if release:
        patienter(maintenant, release.get("attendre", 0))

    if not definitif:
        attendre = release.get("attendre", 0) if release else 0
        if ligne["demandee"] is not None:  # à la demande : le compte ne change pas
            if ligne["prochaine"] is not None:
                champs["prochaine"] = max(ligne["prochaine"], maintenant + max(DELAIS[0], attendre))
        elif attendre and ligne["reports"] < REPORTS_429:
            champs.update(reports=ligne["reports"] + 1,
                          prochaine=maintenant + max(attendre, REPORT_JOB))
        else:
            faites = champs["tentatives"] = ligne["tentatives"] + 1
            if faites < len(DELAIS):
                champs["prochaine"] = maintenant + max(DELAIS[faites], attendre)
            else:
                definitif, detail = True, _ABANDON

    if definitif:
        champs["prochaine"] = None
        final = min((o for o in (outcome, data["autres"]) if o), key=resultats.PRIORITE.index)
        numero = (release and release["tracker_id"]) or None
        if not db.db_verification_conclure(path, job_id, final, detail, numero):
            db.db_verification_supprimer(path, job_id)  # historique effacé ou remplacé
            return
        _conclure(ligne, outcome, final, detail, numero)
        if outcome != "incertain":
            db.db_verification_supprimer(path, job_id)
            return
        champs["data"] = {**data, "notifie": True}
    db.db_verification_maj(path, job_id, **champs)


def _conclure(ligne: dict, outcome: str, final: str, detail: str, numero) -> None:
    """Le job encore en mémoire et le webhook, une fois par issue."""
    from core.job import _fire_webhook

    data = ligne["data"]
    try:
        numeros.suivre(data["item"], [{"outcome": outcome, "tmdb_id": data["fiche"].get("tmdb_id")}])
    except Exception:
        _log.exception("Numéro TMDB non retenu")
    with _jobs_lock:
        job = _jobs.get(ligne["job_id"])
    if job is not None and job.status not in ("pending", "running"):
        job.appliquer_verification(data["run"], data["fiche"]["chemin"], outcome, detail, numero)
    else:  # redémarrage ou job retiré de la liste
        job = _job_d_apres_la_base(ligne, final, detail, numero)
    # Un incertain définitif déjà annoncé ne l'est pas deux fois
    if not (outcome == "incertain" and data.get("notifie")):
        _fire_webhook(job)


def _job_d_apres_la_base(ligne: dict, final: str, detail: str, numero) -> SimpleNamespace:
    """Ce que l'historique sait du job : ses autres releases peuvent encore attendre."""
    path, data = ligne["path"], ligne["data"]
    releases = {r["path"]: {"name": r["name"], "outcome": r["outcome"], "detail": r["detail"] or "",
                            "tracker_id": r["tracker_id"] or "", **refus.depuis_colonnes(r)}
                for r in db.db_history_du_job(ligne["job_id"])}
    releases[path] = {"name": data["nom"], "outcome": final, "detail": detail,
                      "tracker_id": numero or ""}
    releases = list(releases.values())
    outcome, raison = resultats.bilan(releases)
    # « inconnu » : une commande n'a pas conclu, le job n'est pas réussi
    reussi = (outcome == "en_seed" and not data.get("interrompu")
              and all(r["outcome"] != "inconnu" for r in releases))
    return SimpleNamespace(
        id=ligne["job_id"], item=data["item"], outcome=outcome, detail=raison,
        status="cancelled" if data["annule"] else "done" if reussi else "error",
        started_at=data["started_at"], ended_at=datetime.now().isoformat(),
        releases=releases,
        releases_publiques=lambda: [{**r, **refus.public(r)} for r in releases],
    )


def _annoncer(job_id: str) -> None:
    with _jobs_lock:
        job = _jobs.get(job_id)
    if job is None or job.status in ("pending", "running"):
        return
    try:
        socketio.emit("job_status", {
            "id": job.id, "status": job.status, "ended_at": job.ended_at, "outcome": job.outcome,
            "detail": job.detail, "releases": job.releases_publiques(),
            "verifications": etats_du_job(job.id), "verification": True,
        })
    except Exception:
        _log.exception("Émission Socket.IO impossible")


# ── Fil ───────────────────────────────────────────────────────────────────────

def _boucle() -> None:
    while True:
        try:
            _reveil.clear()
            if not executer_une():
                _reveil.wait(PERIODE)
        except Exception:
            _log.exception("Vérification des envois incertains")
            time.sleep(PERIODE)


def demarrer() -> None:
    try:
        # Une vérification laissée par l'instance précédente
        for ligne in db.db_verifications():
            resultats.arreter_ancien(_identifiant(ligne["path"]))
    except Exception:
        _log.exception("Reprise des vérifications")
    threading.Thread(target=_boucle, daemon=True, name="Verifications").start()
