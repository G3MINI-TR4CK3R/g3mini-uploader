# -*- coding: utf-8 -*-
"""« Envoyer aussi l'épisode 1 avec une saison 1 » : coché, comme avant ; décoché, la saison seule."""
import sys
from pathlib import Path

import pytest

ICI = Path(__file__).resolve()
sys.path[:0] = [str(ICI.parents[2]), str(ICI.parent), str(ICI.parents[1])]

pytest.importorskip("pydantic")
pytest.importorskip("flask")

from banc_dashboard import Dashboard  # noqa: E402
from core import conf  # noqa: E402
from core.job import Job, chemins_envoyes  # noqa: E402
from test_auto_envoi import SAISONS, banc, commandes, envoyes, film, integrale, saison, video  # noqa: E402,F401

Q = "1080p.WEB.H264-BONNE"


@pytest.fixture()
def regler(monkeypatch):
    """Change le réglage de la page, coché au départ comme à l'installation."""
    vrai = conf.load_web_config
    choix = {}
    monkeypatch.setattr(conf, "load_web_config", lambda: {**vrai(), **choix})
    choix.update(envoi_episode_1=conf._web_defaults()["envoi_episode_1"])
    return lambda voulu, **autres: choix.update(envoi_episode_1=voulu, **autres)


def dossier(racine, nom, *fichiers) -> Path:
    for f in fichiers:
        (racine / nom / f).parent.mkdir(parents=True, exist_ok=True)
        (racine / nom / f).write_bytes(b"x" * 1024)
    return racine / nom


def lignes(tmp_path) -> dict:
    """Chaque sorte de ligne du tableau, avec l'épisode trouvé par l'analyse ou non."""
    s1 = dossier(tmp_path, f"Lost.S01.{Q}", f"Lost.S01E01.{Q}.mkv", f"Lost.S01E02.{Q}.mkv")
    tout = dossier(tmp_path, f"Lost.INTEGRALE.{Q}", f"Lost.S01.{Q}/Lost.S01E01.{Q}.mkv")
    seul = dossier(tmp_path, f"Dark.S01E01.{Q}", f"Dark.S01E01.{Q}.mkv")
    return {
        "saison": {"type": "season", "path": str(s1), "episode_upload": str(s1 / f"Lost.S01E01.{Q}.mkv")},
        "saison_non_cherche": {"type": "season", "path": str(s1)},
        "integrale": {"type": "integrale", "path": str(tout), "seasons": [str(tout / f"Lost.S01.{Q}")]},
        "episode_en_dossier": {"type": "season", "path": str(seul), "season_num": 1, "episode_num": 1},
        "episode": {"type": "file", "path": str(s1 / f"Lost.S01E01.{Q}.mkv")},
    }


def creer(ligne) -> dict:
    """L'élément de job fait à partir d'une ligne cochée à la main."""
    from routes import jobs
    (item, _), = jobs.a_envoyer([{"id": "ligne", "name": Path(ligne["path"]).name,
                                  "status": "pending", **ligne}], [])
    return item


def envoie_e01(item) -> bool:
    return any(Path(c).name.startswith(("Lost.S01E01", "Dark.S01E01")) for c in chemins_envoyes(item))


def test_coche_par_defaut():
    assert conf._web_defaults()["envoi_episode_1"] is True


@pytest.mark.parametrize("cas, decoche", [
    ("saison", False), ("saison_non_cherche", False), ("integrale", False),
    ("episode_en_dossier", True), ("episode", True)])     # un épisode choisi à part part toujours
def test_envoi_a_la_main(regler, tmp_path, cas, decoche):
    ligne = lignes(tmp_path)[cas]
    assert envoie_e01(creer(ligne))
    regler(False)
    # La page ne peut pas passer outre
    item = creer({**ligne, "episode_1": True})
    assert envoie_e01(item) is decoche
    assert ligne["path"] in chemins_envoyes(item) or cas == "episode_en_dossier"
    # Ni la commande ni les chemins suivis (historique, « en cours ») ne gardent l'épisode
    job = Job(item, "unit3dup", False)
    assert any("E01" in c for c in job.chemins if c.endswith(".mkv")) is (cas in ("episode", "episode_en_dossier"))


def test_un_job_garde_le_choix_de_sa_creation(regler, tmp_path, monkeypatch):
    """Relance à la main, relance automatique, file d'avant la mise à jour."""
    from flask import Flask
    from core import job as jobs
    from routes import jobs as routes
    ligne, crees = lignes(tmp_path)["saison"], []
    for module in (jobs, routes):
        monkeypatch.setattr(module, "ajouter_job", lambda j, **_: crees.append(j.item))
    monkeypatch.setattr(routes.socketio, "emit", lambda *a, **_: None)
    monkeypatch.setattr(jobs.envoi, "equipes_envoyees", lambda *a, **_: None)
    app = Flask("banc")
    app.register_blueprint(routes.bp)
    for voulu in (True, False):
        regler(voulu)
        vieux = Job({**creer(ligne), "id": f"vieux-{voulu}"}, "unit3dup", False)
        vieux.status, vieux.outcome = "error", "refuse"
        monkeypatch.setitem(routes._jobs, vieux.id, vieux)
        regler(not voulu, auto_retry_on_error=True)
        assert app.test_client().post(f"/api/jobs/{vieux.id}/retry", json={}).status_code == 200
        assert envoie_e01(crees.pop()) is voulu
        jobs._auto_retry(vieux)
        assert envoie_e01(crees.pop()) is voulu
        # Saison seule : un seul nom, il se corrige à la relance, sans ligne S01E01
        fiche = app.test_client().get(f"/api/jobs/{vieux.id}/retry").get_json()["item"]
        assert (fiche is None) if voulu else (fiche["episode_1"] is False)
    # Un job mis en file avant la mise à jour ne dit rien : comme avant
    assert envoie_e01({"id": "a", "name": Path(ligne["path"]).name, **ligne})


@pytest.mark.parametrize("cas", ["saison", "integrale"])
@pytest.mark.parametrize("voulu", [True, False])
def test_la_fenetre_des_noms_montre_ce_qui_part(regler, tmp_path, cas, voulu):
    from routes import jobs
    regler(voulu)
    item = {**lignes(tmp_path)[cas], "name": "Lost.S01", "episode_1": voulu}
    montres = [s["type"] for s in jobs._build_sub_items(item)]
    assert ("episode" in montres) is voulu
    assert ("season" in montres) is (cas == "integrale")


@pytest.mark.parametrize("corps, montre", [({}, False), ({"episode_1": True}, True)])
def test_la_fenetre_suit_le_reglage_ou_le_job_relance(regler, tmp_path, corps, montre):
    from flask import Flask
    from routes import jobs
    app = Flask("banc")
    app.register_blueprint(jobs.bp)
    regler(False)
    ligne = {**lignes(tmp_path)["saison"], "id": "a", "name": f"Lost.S01.{Q}", **corps}
    rendu, = app.test_client().post("/api/normalize", json={"items": [ligne]}).get_json()["items"]
    assert [s["type"] for s in rendu["sub_items"]] == (["episode"] if montre else [])


# ── Envoi automatique ────────────────────────────────────────────────────────

def test_envoi_automatique(banc, regler):  # noqa: F811
    banc.reglages["rules"] = SAISONS
    saison(banc, "Lost")
    assert envoyes(banc) == ["Lost.S01"] and commandes(banc) == 2
    regler(False)
    assert envoyes(banc) == ["Lost.S01"] and commandes(banc) == 1
    assert banc.autoscan.get_status()["envoi"]["envoyes"] == 1


def test_le_maximum_ne_compte_plus_l_episode(banc, regler):  # noqa: F811
    banc.reglages["rules"] = SAISONS
    banc.reglages["auto_upload"]["max_per_run"] = 2
    saison(banc, "Lost")
    film(banc, "Ronin.1998")
    assert envoyes(banc) == ["Lost.S01"]
    regler(False)
    assert envoyes(banc) == ["Lost.S01", "Ronin.1998"]


def test_l_equipe_d_un_episode_qui_ne_part_pas_ne_compte_pas(banc, regler):  # noqa: F811
    banc.reglages["rules"] = SAISONS
    video(banc, f"Lost.S01.{Q}/Lost.S01E01.1080p.WEB.H264-AUTRE.mkv")
    assert envoyes(banc) == []
    regler(False)
    assert envoyes(banc) == ["Lost.S01"]


def test_decoche_pendant_la_vague(banc, regler, monkeypatch):  # noqa: F811
    controler = banc.controler
    monkeypatch.setattr("core.duplicate.apply_duplicate_checks",
                        lambda items, *a, **k: regler(False) or controler(items))
    integrale(banc)
    assert len(envoyes(banc)) == 1 and commandes(banc) == 4      # le dossier et trois saisons


# ── Historique ───────────────────────────────────────────────────────────────

@pytest.mark.parametrize("voulu", [True, False])
def test_l_historique_ne_note_que_ce_qui_est_parti(tmp_path, voulu):
    base = tmp_path / "d"
    d = Dashboard(base, {"envoi_episode_1": voulu})
    pack = dossier(tmp_path, f"Lost.S01.{Q}", f"Lost.S01E01.{Q}.mkv", f"Lost.S01E02.{Q}.mkv")
    parti = {"releases": [{"resultat": "en_seed", "etapes": ["envoi"], "envoi_parti": True}], "code": 0}
    d.plan(*[parti] * (1 + voulu))
    try:
        bilan = d.executer(f"""
        from core import db
        job = lancer(creer(type="season", name={pack.name!r}, path={str(pack)!r}, episode_1={voulu}))
        finir()
        bilan["chemins"] = sorted(db.db_history_paths_set())
        """)
    finally:
        d.nettoyer()
    assert len(bilan["lancements"]) == 1 + voulu
    attendus = [str(pack)] + ([str(pack / f"Lost.S01E01.{Q}.mkv")] if voulu else [])
    assert bilan["chemins"] == attendus


# ── Page ─────────────────────────────────────────────────────────────────────

def test_la_case_est_lue_et_enregistree():
    web = ICI.parents[1]
    js = (web / "static/js/settings.js").read_text(encoding="utf-8")
    assert 'setChk("src-envoi_episode_1",     web.envoi_episode_1 !== false)' in js
    assert 'envoi_episode_1: getChk("src-envoi_episode_1")' in js
    assert 'id="src-envoi_episode_1" checked' in (web / "templates/settings.html").read_text(encoding="utf-8")
