# -*- coding: utf-8 -*-
"""Le nom envoyé se lit sur la carte et l'historique, et se corrige à la relance d'un refus."""
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from banc_dashboard import Dashboard  # noqa: E402

WEB = Path(__file__).resolve().parents[1]
QUALITE = "1080p.WEB.H264"


def test_nom_envoye_sans_le_reste_de_la_fiche():
    from core import refus

    release = {"fiche": {"nom_envoye": "Nom.Envoye-EQUIPE", "archive": "/secret/a.torrent",
                         "chemin": "/secret"}}
    attendu = {"nom_envoye": "Nom.Envoye-EQUIPE"}
    assert refus.public(release) == attendu
    # Gardé dans l'historique, puis relu
    assert refus.public(refus.depuis_colonnes(refus.colonnes(release))) == attendu


def test_du_journal_a_la_carte_a_l_historique_et_au_webhook(tmp_path):
    scenario = """
    from flask import Flask
    import routes.history
    routes.history.get_qbit_torrents = lambda: ([], None)
    app = Flask("banc")
    app.register_blueprint(routes.history.bp)
    job = lancer(creer())
    finir()
    bilan["lignes"] = app.test_client().get("/api/history").get_json()["rows"]
    """
    d = Dashboard(tmp_path / "d", {"webhook_url": "http://hook.invalid/x"})
    try:
        d.plan({"releases": [{"resultat": "refuse", "etapes": ["envoi"], "envoi_parti": False}],
                "code": 1})
        bilan = d.executer(scenario)
    finally:
        d.nettoyer()
    carte = bilan["jobs"]["banc-0001"]["releases"][0]
    for vu in (carte, bilan["lignes"][0], bilan["webhooks"][0]["releases"][0]):
        assert vu["nom_envoye"] == carte["name"]
        assert "fiche" not in vu and "archive" not in vu


def test_la_page_affiche_le_nom_envoye():
    js = (WEB / "static/js/outcomes.js").read_text(encoding="utf-8")
    assert js.count("_nomEnvoyeHtml(r)") == 3      # définition, une release, plusieurs
    assert "_outcomeEsc(r.nom_envoye)" in js


# ── Relance avec un nom corrigé ───────────────────────────────────────────────

@pytest.fixture()
def banc(tmp_path, monkeypatch):
    pytest.importorskip("pydantic")
    from flask import Flask
    from core import job as jobs
    from routes import jobs as routes

    crees = []
    monkeypatch.setattr(routes, "charger_cli", lambda: None)
    monkeypatch.setattr(routes, "load_web_config", lambda: {})
    monkeypatch.setattr(routes, "ajouter_job", lambda job, **_: crees.append(job.item))
    monkeypatch.setattr(routes, "socketio", SimpleNamespace(emit=lambda *a: None))
    app = Flask("banc")
    app.register_blueprint(routes.bp)
    client = app.test_client()

    def refuse(outcome="refuse", envoi=False, source="Film.2020.FRENCH", **item):
        chemin = tmp_path / f"{source}.{QUALITE}-EQUIPE.mkv"
        chemin.write_bytes(b"x")
        job = jobs.Job({"id": "vieux", "name": chemin.name, "path": str(chemin), "type": "file",
                        "tmdb_id": 12, "tmdb_origin": "US", "doublons_confirmes": ["7"],
                        "auto": True, **item}, "unit3dup", False)
        job.status, job.outcome, job._envoi = "error", outcome, envoi
        job.releases = [{"fiche": {"nom_envoye": "Dernier.Nom.2020-EQUIPE", "archive": "/a"}}]
        monkeypatch.setitem(routes._jobs, "vieux", job)
        return job

    return SimpleNamespace(
        crees=crees, refuse=refuse,
        info=lambda: client.get("/api/jobs/vieux/retry").get_json(),
        relancer=lambda **corps: client.post("/api/jobs/vieux/retry", json=corps))


def test_fenetre_preremplie_avec_le_dernier_nom_envoye(banc):
    job = banc.refuse(custom_name="Saisi-EQUIPE")
    recu = banc.info()
    assert recu["nom"] == "Dernier.Nom.2020-EQUIPE"
    assert recu["item"]["id"] == "vieux" and recu["item"]["tmdb_id"] == 12
    job.releases = []
    assert banc.info()["nom"] == "Saisi-EQUIPE"


@pytest.mark.parametrize("cas", [
    {"outcome": "erreur"}, {"envoi": True}, {"type": "integrale"}, {"type": "collection"},
    {"sub_custom_names": {"a": "b"}}, {"files": [], "tmdb_id": 0, "name": "x", "type": "season",
                                       "episode_upload": "/x/S01E01.mkv"},
])
def test_les_autres_cas_gardent_la_relance_simple(banc, cas):
    banc.refuse(**cas)
    assert banc.info() == {"item": None}
    reponse = banc.relancer(custom_name="Autre.2020-EQUIPE")
    assert (reponse.status_code, reponse.get_json()["error"]) == (409, "nom_refuse")
    assert not banc.crees


def test_relance_avec_le_nom_corrige(banc):
    banc.refuse(custom_name="Saisi-EQUIPE")
    nom = "Corrige.2020.FRENCH.1080p.WEB.H264-EQUIPE"
    reponse = banc.relancer(custom_name=f"  {nom} ", noms_confirmes=[nom, "Autre"],
                            doublons_confirmes=["99"], tmdb_id=999)
    assert reponse.status_code == 200
    item, = banc.crees
    assert (item["custom_name"], item["noms_confirmes"]) == (nom, [nom])
    assert (item["tmdb_id"], item["tmdb_origin"], item["doublons_confirmes"]) == (12, "US", ["7"])
    assert "auto" not in item and item["id"] != "vieux"


def test_nom_non_confirme_et_relance_sans_nom(banc):
    banc.refuse()
    assert banc.relancer(custom_name="Corrige.2020-EQUIPE").status_code == 200
    assert banc.relancer().status_code == 200
    assert banc.crees[0]["noms_confirmes"] == []
    assert "custom_name" not in banc.crees[1]


def test_corrige_en_serie_le_numero_du_film_tombe(banc):
    banc.refuse()
    assert banc.relancer(custom_name="Serie.S01E02.FRENCH-EQUIPE").status_code == 200
    assert (banc.crees[0]["tmdb_id"], banc.crees[0]["tmdb_origin"]) == (0, "")


@pytest.mark.parametrize("nom", ["", "   ", 5, None, "A" * 256, "Nom\nAutre", "Nom\x00"])
def test_noms_refuses(banc, nom):
    banc.refuse()
    reponse = banc.relancer(custom_name=nom, noms_confirmes=[nom])
    assert (reponse.status_code, reponse.get_json()["error"]) == (409, "nom_refuse")
    assert not banc.crees


@pytest.mark.parametrize("source, nom", [
    ("Serie.S01E01E02.FRENCH", "Serie.FRENCH-EQUIPE"),       # « plusieurs »
    ("Serie.28.FRENCH", "Serie.28.FRENCH-EQUIPE"),           # « numero »
])
def test_doutes_non_contournables(banc, source, nom):
    banc.refuse(source=source, tmdb_id=0)
    reponse = banc.relancer(custom_name=nom, noms_confirmes=[nom])
    assert (reponse.status_code, reponse.get_json()["error"]) == (409, "nom_refuse")
    assert not banc.crees
    # Un nom qui tranche lève le doute, comme dans la fenêtre
    corrige = "Serie.S01E02.FRENCH-EQUIPE"
    assert banc.relancer(custom_name=corrige, noms_confirmes=[corrige]).status_code == 200


def test_film_de_collection_ne_devient_pas_un_episode(banc):
    banc.refuse(tmdb_genre="movie", files=[])
    assert banc.relancer(custom_name="Serie.S01E02-EQUIPE").status_code == 409
    assert not banc.crees


def test_la_page_reutilise_la_fenetre_des_noms():
    js = (WEB / "static/js/dashboard-jobs.js").read_text(encoding="utf-8")
    assert "_openVerifyModal([info.item], { jid, btn, nom: info.nom })" in js
    assert "_relancer(jid, btn, { custom_name, noms_confirmes })" in js


def _fonction(nom):
    js = (Path(__file__).resolve().parents[1] / "static" / "js" / "dashboard-jobs.js").read_text(encoding="utf-8")
    return js.split(f"\nfunction {nom}(", 1)[1].split("\n}\n", 1)[0]


def test_duree_estimee_retiree_quand_plus_rien_n_attend():
    """Badge « ~25s » ôté dès qu'un job démarre ou finit, « File » relue à chaque changement."""
    assert 'if (status !== "pending") card.querySelector(".job-eta-badge")?.remove();' in _fonction("applyStatus")
    assert "updateQueueEta();" in _fonction("updateBadge")
