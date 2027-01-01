# -*- coding: utf-8 -*-
"""La page dit la vraie raison d'un refus : historique, lien vers la fiche, webhook."""
import json
import re
import sqlite3
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from banc_dashboard import Dashboard  # noqa: E402

from core import conf  # noqa: E402

WEB = Path(__file__).resolve().parents[1]
GEMINI = "https://gemini.invalid"
EXISTANT = [{"id": 77, "name": "Film.Deja.La-AAA"}]


@pytest.fixture()
def adresse(monkeypatch):
    # Chargés avant le remplacement : sinon ils garderaient le faux réglage pour les tests suivants
    from core import checker, duplicate, gemini_inventory  # noqa: F401

    reglee = {"url": GEMINI}
    monkeypatch.setattr(conf, "load_unit3dbot",
                        lambda: {"TRACKER_CONFIG": {"Gemini_URL": reglee["url"]}})
    return reglee


@pytest.fixture()
def base(tmp_path, monkeypatch):
    from core import db

    monkeypatch.setattr(db, "DB_PATH", tmp_path / "history.db")
    monkeypatch.setattr(db, "_db_existed", True)
    db.init_db()
    return db


def _entree(**champs):
    return {"type": "file", "tag": "", "processed_at": "2026-01-01T00:00:00", "status": "error",
            "job_id": "j1", "source": None, "tracker_id": None, "outcome": "refuse",
            "detail": "a", **champs}


# ── Lien vers la fiche ────────────────────────────────────────────────────────

def test_lien_bati_avec_l_adresse_reglee(adresse):
    from core import refus

    recu = [{"id": 77, "name": "A", "url": "https://pirate.invalid/?cle=1"},
            {"id": "77/../x", "name": "B"}, {"id": True, "name": "C"}, "texte"]
    public = refus.public({"motif": "contenu", "existants": recu})
    assert public["existants"] == [{"id": 77, "name": "A", "url": f"{GEMINI}/torrents/77"}]


@pytest.mark.parametrize("url", ["", "javascript:alert(1)", "ftp://gemini.invalid", "gemini.invalid",
                                 "http://[abc"])
def test_sans_adresse_web_pas_de_lien(adresse, url):
    from core import refus

    adresse["url"] = url
    assert refus.public({"existants": EXISTANT})["existants"] == EXISTANT


def test_adresse_sans_identifiants_ni_parametres(adresse):
    from core import refus

    adresse["url"] = "https://moi:motdepasse@gemini.invalid:8443/site/?cle=1"
    url = refus.public({"existants": EXISTANT})["existants"][0]["url"]
    assert url == "https://gemini.invalid:8443/site/torrents/77"


def test_nom_corrige_seulement_s_il_differe_du_nom_envoye(adresse):
    from core import refus

    release = {"nom_enregistre": "A", "corrections": ["x"], "fiche": {"nom_envoye": "A"}}
    assert refus.public(release) == {"nom_envoye": "A"}
    release["nom_enregistre"] = "B"
    assert refus.public(release) == {"nom_envoye": "A", "nom_enregistre": "B", "corrections": ["x"]}


# ── Base ──────────────────────────────────────────────────────────────────────

def test_base_ancienne_lisible_et_ancienne_version_ecrit_toujours(tmp_path, monkeypatch):
    from core import db

    fichier = tmp_path / "history.db"
    ancien = ("INSERT OR REPLACE INTO history (path,name,type,tag,processed_at,status,job_id,"
              "source,tracker_id,outcome,detail) VALUES (?,'n','file','','','error','j',NULL,NULL,"
              "'refuse','d')")
    with sqlite3.connect(fichier) as conn:
        conn.execute("CREATE TABLE history (path TEXT PRIMARY KEY, name TEXT, type TEXT, tag TEXT, "
                     "processed_at TEXT, status TEXT, job_id TEXT, source TEXT, tracker_id TEXT, "
                     "outcome TEXT, detail TEXT)")
        conn.execute(ancien, ("/a",))
    monkeypatch.setattr(db, "DB_PATH", fichier)
    monkeypatch.setattr(db, "_db_existed", True)
    db.init_db()
    assert db.db_history_query()[0][0]["motif"] is None
    with sqlite3.connect(fichier) as conn:
        conn.execute(ancien, ("/b",))
    assert db.db_history_query()[1] == 2


def test_motif_garde_puis_efface_par_la_verification(base):
    infos = json.dumps({"nom_enregistre": "B"})
    base.db_record_job_history({"/a": _entree(outcome="incertain", motif="inattendu", infos=infos)})
    assert base.db_load_history()["/a"]["motif"] == "inattendu"
    base.db_save_history(base.db_load_history())
    assert base.db_history_du_job("j1")[0]["infos"] == infos
    assert base.db_verification_conclure("/a", "j1", "en_seed", "", "5")
    ligne = base.db_history_query()[0][0]
    assert (ligne["motif"], ligne["infos"]) == (None, None)


def test_verification_sur_le_job_en_memoire_efface_le_motif(adresse):
    from core.job import Job

    job = Job({"id": "j1", "name": "a", "path": "/a", "type": "file"}, "unit3dup", False)
    job.releases = [{"run": 0, "path": "/a", "name": "a", "outcome": "incertain", "detail": "",
                     "tracker_id": "", "motif": "inattendu", "existants": EXISTANT}]
    job.appliquer_verification(0, "/a", "en_seed", "", "5")
    assert "motif" not in job.releases_publiques()[0]
    assert "existants" not in job.releases_publiques()[0]


# ── Du journal à la carte, à l'historique et au webhook ───────────────────────

_SCENARIO = """
from flask import Flask
import routes.history
routes.history.get_qbit_torrents = lambda: ([], None)
app = Flask("banc")
app.register_blueprint(routes.history.bp)
job = lancer(creer())
finir()
bilan["lignes"] = app.test_client().get("/api/history").get_json()["rows"]
"""


def test_du_journal_a_la_page(tmp_path):
    d = Dashboard(tmp_path / "d", {"webhook_url": "http://hook.invalid/x"})
    try:
        d.plan({"releases": [{"resultat": "doublon", "motif": "contenu", "detail": "Doublon.\nA",
                              "existants": EXISTANT}], "code": 4})
        bilan = d.executer(_SCENARIO)
    finally:
        d.nettoyer()
    carte = bilan["jobs"]["banc-0001"]["releases"][0]
    ligne = bilan["lignes"][0]
    webhook = bilan["webhooks"][0]
    for vu in (carte, ligne, webhook["releases"][0]):
        assert (vu["motif"], [r["id"] for r in vu["existants"]]) == ("contenu", [77])
        assert vu["existants"][0]["url"].startswith("https://")
        assert vu["existants"][0]["url"].endswith("/torrents/77")
    assert (webhook["motif"], webhook["detail"]) == ("contenu", "Doublon.\nA")


@pytest.mark.parametrize("format_, attendu", [("raw", ""), ("discord", "B : Trop de tes envois")])
def test_webhook_motif_de_la_bonne_release(monkeypatch, adresse, format_, attendu):
    """A refusée pour son nom (motif inconnu), B pour le quota : rien n'est mélangé."""
    import requests

    from core import job as jobs

    envois = []
    monkeypatch.setattr(conf, "load_web_config",
                        lambda: {"webhook_url": "http://hook.invalid", "webhook_format": format_})
    monkeypatch.setattr(requests, "post", lambda url, json, **_: envois.append(json))
    releases = [{"name": "A", "outcome": "refuse", "detail": "Tags non reconnus"},
                {"name": "B", "outcome": "refuse", "detail": "attente", "motif": "quota"}]
    jobs._fire_webhook(SimpleNamespace(
        id="j", item={"name": "a"}, status="error", started_at="", ended_at="", outcome="refuse",
        detail="Tags non reconnus", releases=releases, releases_publiques=lambda: releases))
    if format_ == "raw":
        assert envois[0]["motif"] == attendu
    else:
        champs = {c["name"]: c["value"] for c in envois[0]["embeds"][0]["fields"]}
        assert champs["Explication"].startswith(attendu)


@pytest.mark.parametrize("infos", ["[]", "null", "3", "{", None])
def test_precisions_illisibles(infos):
    from core import refus

    assert refus.depuis_colonnes({"motif": "cle", "infos": infos}) == {"motif": "cle"}


def test_discord_explication_en_francais_avant_le_detail(monkeypatch, adresse):
    import requests

    from core import job as jobs

    envois = []
    monkeypatch.setattr(conf, "load_web_config",
                        lambda: {"webhook_url": "http://hook.invalid", "webhook_format": "discord"})
    monkeypatch.setattr(requests, "post", lambda url, json, **_: envois.append(json))
    releases = [{"name": "a", "outcome": "refuse", "detail": "d", "motif": "quota"}]
    jobs._fire_webhook(SimpleNamespace(
        id="j", item={"name": "a"}, status="error", started_at="", ended_at="", outcome="refuse",
        detail="d", releases=releases, releases_publiques=lambda: releases))
    champs = [(c["name"], c["value"]) for c in envois[0]["embeds"][0]["fields"]]
    fr = json.loads((WEB / "static" / "locales" / "fr.json").read_text(encoding="utf-8"))
    noms = [n for n, _ in champs]
    assert noms.index("Explication") < noms.index("Détail")
    assert dict(champs)["Explication"] == f"{fr['outcome.motif.quota']} {fr['outcome.faire.quota']}"


# ── Langues ───────────────────────────────────────────────────────────────────

def test_chaque_motif_est_explique_dans_les_cinq_langues():
    from core import refus

    js = (WEB / "static" / "js" / "outcomes.js").read_text(encoding="utf-8")
    liste = re.search(r"const MOTIFS = (\[.*?\]);", js, re.S)[1]
    assert tuple(json.loads(liste)) == refus.MOTIFS
    # Les motifs de la lecture de la réponse sont tous expliqués
    lecture = (WEB.parent / "unit3dup" / "reponse.py").read_text(encoding="utf-8")
    for motif in refus.MOTIFS:
        assert f'"{motif}"' in lecture, motif
    for langue in ("fr", "en", "es", "it", "de"):
        textes = json.loads((WEB / "static" / "locales" / f"{langue}.json").read_text(encoding="utf-8"))
        for cle in [f"outcome.{q}.{m}" for m in refus.MOTIFS for q in ("motif", "faire")] + [
                "outcome.existant", "outcome.nom_corrige"]:
            assert textes.get(cle), (langue, cle)
