# -*- coding: utf-8 -*-
"""Exécute un scénario dans un dashboard isolé (copie de ``web/``).

Usage : ``lanceur_resultat.py <dossier> <scénario.py> <ports autorisés>``. Le
scénario remplit ``bilan`` ; les webhooks et les événements sont enregistrés.
"""
import sys
from pathlib import Path

# Comme ``app.py`` : eventlet se greffe avant tout autre import
if len(sys.argv) > 1 and (Path(sys.argv[1]) / "eventlet").exists():
    import eventlet

    eventlet.monkey_patch()

    import socket

    if not hasattr(socket.socket, "sendmsg"):  # absente de GreenSocket, voulue par la garde
        def sendmsg(*args, **kwargs):
            raise OSError("sendmsg interdit dans le banc")

        socket.socket.sendmsg = sendmsg

import json
import logging
import threading
import time
from types import SimpleNamespace

from lanceur_cli import SORTIES_BLOQUEES, poser_garde


def attendre(condition, delai=30.0, quoi="la condition"):
    fin = time.monotonic() + delai
    while time.monotonic() < fin:
        if condition():
            return
        time.sleep(0.02)
    sys.exit(f"délai dépassé en attendant {quoi}")


def main():
    base, scenario = Path(sys.argv[1]), Path(sys.argv[2])
    sys.path[0] = str(base / "web")
    poser_garde({int(p) for p in sys.argv[3].split(",") if p})

    journaux = []

    class Memoire(logging.Handler):
        def emit(self, record):
            journaux.append(record.getMessage())

    logging.getLogger().addHandler(Memoire())
    logging.getLogger().setLevel(logging.INFO)

    import extensions

    evenements = []
    extensions.socketio.emit = lambda nom, donnees=None, **k: evenements.append((nom, donnees))
    import requests

    webhooks = []

    def post(url, json=None, **_):
        webhooks.append(json)
        return SimpleNamespace(status_code=200)

    requests.post = post

    from core import conf, resultats
    resultats.DELAI_ARRET = 0.5
    import shared
    from core import db, job as jobs, saisons, tmdb_search, torrent
    # Saisons complètes selon TMDB : voir test_saisons_completes
    saisons.completude = lambda: SimpleNamespace(lire_pack=lambda chemin: None)
    tmdb_search.saison_retenue = lambda pack, limite, **_: None
    torrent.noms_incomplets = set       # pas de client : voir test_fichiers_stables

    def creer(identifiant="banc-0001", **champs):
        item = {"id": identifiant, "name": "Alpha", "path": str(base / "Alpha.mkv"),
                "type": "file", "status": "pending", **champs}
        return jobs.Job(item, str(conf.VENV_BIN), False)

    def lancer(job):
        with shared._jobs_lock:
            shared._jobs[job.id] = job
        conf.add_to_queue_state(job.id, job.item)
        with shared._queue_cv:
            shared._job_queue.append(job.id)
            shared._queue_cv.notify()
        return job

    def fils():
        return [t for t in threading.enumerate() if t.name.startswith("Job-")]

    def finir():
        """Tous les jobs conclus, relances comprises."""
        attendre(lambda: all(j.ended_at for j in list(shared._jobs.values())) and not fils()
                 and not shared._job_queue, quoi="la fin des jobs")

    def pret(rang=0):
        attendre(lambda: (base / f"pret-{rang}").exists(), quoi=f"la commande {rang}")

    def depasser_le_delai():
        """Délai des jobs dépassé dès que la commande 0 est prête, jamais avant :
        l'horloge des jobs avance alors d'une heure à chaque lecture."""
        avance = [0]

        def heure():
            if (base / "pret-0").exists():
                avance[0] += 3600
            return time.time() + avance[0]

        jobs._time = SimpleNamespace(time=heure)
        jobs._timeout_cache.update(value=1, ts=float("inf"))

    def lignes(chemin):
        return chemin.read_text(encoding="utf-8").splitlines() if chemin.exists() else []

    def bilan_job(job):
        return {
            "id": job.id, "statut": job.status, "outcome": job.outcome, "detail": job.detail,
            "releases": job.releases_publiques(), "sortie": job.console_transcript(),
            "dict": job.to_dict(include_lines=False),
        }

    bilan = {}
    espace = dict(
        base=base, conf=conf, db=db, jobs=jobs, resultats=resultats, shared=shared,
        creer=creer, lancer=lancer, finir=finir, pret=pret, attendre=attendre, fils=fils,
        depasser_le_delai=depasser_le_delai,
        bilan=bilan, bilan_job=bilan_job, webhooks=webhooks, evenements=evenements,
        journaux=journaux, time=time,
    )
    exec(compile(scenario.read_text(encoding="utf-8"), str(scenario), "exec"), espace)

    bilan.update(
        lancements=lignes(base / "lancements"),
        jobs={j.id: bilan_job(j) for j in shared._jobs.values()},
        historique=db.db_load_history(),
        file=sorted(conf.load_queue_state()),
        webhooks=webhooks,
        journaux=journaux,
        fichiers_resultats=sorted(f.name for f in conf.RESULTATS_DIR.iterdir()),
        base_sqlite=str(db.DB_PATH),
        sorties_reseau=SORTIES_BLOQUEES,
    )
    print("@@" + json.dumps(bilan), flush=True)


if __name__ == "__main__":
    main()
