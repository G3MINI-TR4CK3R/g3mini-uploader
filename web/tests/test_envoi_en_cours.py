# -*- coding: utf-8 -*-
"""Une release en file ou en cours d'envoi n'est jamais lancée une seconde fois, même en forçant."""
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

WEB = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(WEB))


@pytest.fixture()
def banc(tmp_path, monkeypatch):
    pytest.importorskip("flask")
    from flask import Flask
    from core import conf, db, job as jobs
    from routes import jobs as routes

    actifs, en_ligne = {}, set()
    for module in (jobs, routes):
        monkeypatch.setattr(module, "_jobs", actifs)
        monkeypatch.setattr(module, "socketio", SimpleNamespace(emit=lambda *a: None))
    monkeypatch.setattr(jobs, "_job_queue", [])
    monkeypatch.setattr(jobs, "add_to_queue_state", lambda *a: None)
    monkeypatch.setattr(conf, "load_queue_state", dict)
    monkeypatch.setattr(db, "db_history_en_ligne", lambda chemins: bool(en_ligne & set(chemins)))
    monkeypatch.setattr(routes, "load_web_config", dict)
    # Pas de lancement : le scheduler ne voit pas cette file
    monkeypatch.setattr(jobs, "_queue_cv", _Verrou())
    app = Flask("banc")
    app.register_blueprint(routes.bp)
    client = app.test_client()

    def ajouter(chemin, force=False, **plus):
        return client.post("/api/jobs", json={"force": force, "items": [
            {"id": "ligne1", "name": Path(chemin).name, "path": str(chemin), "type": "file",
             "status": "pending", **plus}]}).get_json()
    return SimpleNamespace(jobs=actifs, en_ligne=en_ligne, ajouter=ajouter, client=client,
                           film=tmp_path / "Film.mkv", dossier=tmp_path)


class _Verrou:
    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False

    def notify(self):
        pass


@pytest.mark.parametrize("statut", ["pending", "running"])
def test_forcer_ne_double_pas_un_envoi_en_cours(banc, statut):
    premier, = banc.ajouter(banc.film)["created"]
    banc.jobs[premier["id"]].status = statut
    for force in (False, True):
        reponse = banc.ajouter(banc.film, force)
        assert reponse["created"] == [] and reponse["a_confirmer"] == []
        assert [r["id"] for r in reponse["en_cours"]] == ["ligne1"]
    assert len(banc.jobs) == 1


def test_forcer_reste_possible_une_fois_fini(banc):
    premier, = banc.ajouter(banc.film)["created"]
    banc.jobs[premier["id"]].status = "done"
    banc.en_ligne.add(str(banc.film))
    reponse = banc.ajouter(banc.film)
    assert len(reponse["a_confirmer"]) == 1 and reponse["en_cours"] == []
    assert len(banc.ajouter(banc.film, True)["created"]) == 1


def test_relance_refusee_pendant_un_autre_envoi(banc):
    ancien, = banc.ajouter(banc.film)["created"]
    banc.jobs[ancien["id"]].status = "error"
    assert len(banc.ajouter(banc.film)["created"]) == 1
    r = banc.client.post(f"/api/jobs/{ancien['id']}/retry", json={"force": True})
    assert r.status_code == 409 and r.get_json()["error"] == "en_cours"
    assert len(banc.jobs) == 2


def test_la_page_suit_les_jobs():
    js = {n: (WEB / f"static/js/{n}.js").read_text(encoding="utf-8")
          for n in ("dashboard", "dashboard-scan", "dashboard-jobs")}
    # Liste, statut ; relève et liste vidée, relance
    assert js["dashboard"].count("_majEnvois();") == 2
    assert js["dashboard-jobs"].count("_majEnvois();") == 3
    # Ni case du haut, ni sélection en masse, ni bouton « Démarrer » ne prennent une ligne en cours
    assert js["dashboard-scan"].count("_prenable(i)") >= 5
    assert "scanItems.filter(i => _prenable(i) && checked.has(i.id))" in js["dashboard-jobs"]
