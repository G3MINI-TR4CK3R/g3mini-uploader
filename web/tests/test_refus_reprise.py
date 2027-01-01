# -*- coding: utf-8 -*-
"""Reprise par l'envoi automatique des refus temporaires, et arrêt de la série."""
import json
import sys
import time
import uuid
from pathlib import Path

import pytest

ICI = Path(__file__).resolve()
sys.path.insert(0, str(ICI.parent))
sys.path.insert(0, str(ICI.parents[1]))
sys.path.insert(0, str(ICI.parents[2]))

pytest.importorskip("pydantic")

from core import conf, db  # noqa: E402

_VRAI_DEJA = db.db_history_outcome_paths
_VRAI_REPRISES = db.db_history_reprises
from test_collections_auto import _Q, Banc  # noqa: E402

TEMPORAIRES = ["maintenance", "limite", "en_cours", "quota", "tmdb"]
_REFUSES = {"quota", "tmdb", "cle", "banni", "droits", "ip", "categorie"}


@pytest.fixture()
def banc(tmp_path, monkeypatch):
    from core import job, resultats, serie
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "t.db")
    monkeypatch.setattr(db, "_db_existed", False)
    db.init_db()
    b = Banc(tmp_path, monkeypatch)
    monkeypatch.setattr(db, "db_history_outcome_paths", _VRAI_DEJA)
    monkeypatch.setattr(db, "db_history_reprises", _VRAI_REPRISES)
    monkeypatch.setattr(conf, "RESULTATS_DIR", tmp_path / "resultats")
    (tmp_path / "resultats").mkdir()
    monkeypatch.setattr(conf, "load_web_config", lambda: b.reglages)
    b.tracker = {"Gemini_URL": "https://tracker.invalid", "Gemini_APIKEY": "a"}
    monkeypatch.setattr(conf, "load_unit3dbot", lambda: {"TRACKER_CONFIG": b.tracker})
    monkeypatch.setattr(job, "add_to_queue_state", lambda *a: None)
    monkeypatch.setattr(job, "remove_from_queue_state", lambda i: b.en_file.pop(i, None))
    monkeypatch.setattr(job, "socketio", sys.modules["extensions"].socketio)
    monkeypatch.setattr(serie, "_arret", None)
    ids = set(job._jobs)
    yield b
    for jid in set(job._jobs) - ids:
        del job._jobs[jid]


def film(banc, nom="Heat.1995") -> str:
    chemin = banc.source / f"{nom}.{_Q}.mkv"
    chemin.write_bytes(b"x" * 1024)
    return str(chemin)


def le_job(chemin, *, auto=True, dans_la_liste=False, **item):
    from core import job
    j = job.Job({"id": str(uuid.uuid4()), "name": Path(chemin).name, "path": chemin,
                 "type": "file", **({"auto": True} if auto else {}), **item}, "unit3dup", False)
    if dans_la_liste:
        job._jobs[j.id] = j
    return j


def conclure(j, motif, *, resultat=None, attendre=0, chemin=None, envoi=False):
    """Fait finir le job comme si la CLI avait noté ce résultat."""
    from core import resultats
    chemin = chemin or j.item["path"]
    resultat = resultat or ("refuse" if motif in _REFUSES else "erreur")
    j.runs[0] = chemin
    resultats.noter_lancement(j.id, 0, chemin)
    ligne = {"etape": "fin", "run": 0, "release": 1, "chemin": chemin, "nom": Path(chemin).name,
             "resultat": resultat, "motif": motif, "attendre": attendre, "envoi_parti": envoi}
    with open(resultats.chemin(j.id), "a", encoding="ascii") as f:
        f.write("\n" + json.dumps(ligne) + "\n")
    j._codes = [0 if resultat == "en_seed" else 3 if envoi else 1]
    j.status = "running"
    j._conclure()
    return j


def ligne(chemin):
    conn = db._connect()
    try:
        return conn.execute("SELECT * FROM history WHERE path=?", (chemin,)).fetchone()
    finally:
        conn.close()


@pytest.mark.parametrize("motif", TEMPORAIRES)
def test_refus_temporaire_repris(banc, motif):
    chemin = film(banc)
    conclure(le_job(chemin), motif)
    assert banc.cycle() == ["Heat.1995"]
    assert banc.jobs[0]["auto"] is True


def test_repris_meme_si_le_job_est_encore_dans_la_liste(banc):
    conclure(le_job(film(banc), dans_la_liste=True), "tmdb")
    assert banc.cycle() == ["Heat.1995"]


@pytest.mark.parametrize("avant", [False, True])
def test_jamais_repris_apres_un_envoi_a_la_main(banc, avant):
    """Le nom et le numéro choisis à la main seraient perdus."""
    chemin = film(banc)
    if avant:
        conclure(le_job(chemin), "tmdb")
    conclure(le_job(chemin, auto=False, custom_name="Autre.nom"), "tmdb")
    assert ligne(chemin)["reprises"] is None and banc.cycle() == []


def test_ligne_d_avant_la_mise_a_jour_jamais_reprise(banc):
    chemin = film(banc)
    conclure(le_job(chemin), "tmdb")
    conn = db._connect(write=True)
    conn.execute("UPDATE history SET reprises=NULL")
    conn.commit()
    conn.close()
    assert banc.cycle() == []


@pytest.mark.parametrize("auto", [True, False])
def test_reprise_annulee_ne_repart_pas(banc, auto):
    from core import job
    chemin = film(banc)
    conclure(le_job(chemin), "tmdb")
    reprise = le_job(chemin, auto=auto, dans_la_liste=True)
    reprise.cancel()
    assert reprise.status == "cancelled"
    del job._jobs[reprise.id]       # « Supprimer les terminés », ou redémarrage
    assert banc.cycle() == [] and ligne(chemin)["outcome"] == "refuse"


def test_pack_parti_en_partie_jamais_annonce_comme_repris(banc):
    dossier = banc.source / "Serie.S01"
    dossier.mkdir()
    j = le_job(str(dossier), type="season")
    j._envoi = True
    from core.conf import add_to_history
    j.status, j.releases = "error", []
    j.resultat_du_chemin = lambda c: ("erreur", "", "")
    j.colonnes_du_chemin = lambda c: {"motif": "quota", "infos": None, "attendre": 0}
    add_to_history(j)
    assert ligne(str(dossier))["motif"] == "quota" and ligne(str(dossier))["reprises"] is None


def test_pas_de_relance_automatique_apres_l_arret(banc, monkeypatch):
    from core import job, serie
    banc.reglages.update(auto_retry_on_error=True)
    ajoutes = []
    monkeypatch.setattr(job, "ajouter_job", lambda j, **k: ajoutes.append(j) or "essai")
    serie.arreter("cle")
    job._auto_retry(le_job(film(banc)))
    assert ajoutes == []
    job._auto_retry(le_job(film(banc), auto=False))
    assert len(ajoutes) == 1


@pytest.mark.parametrize("motif, resultat, envoi", [
    ("categorie", "refuse", False), ("", "erreur", False), ("cle", "refuse", False),
    ("limite", "incertain", True), ("limite", "pas_en_seed", True), ("limite", "en_seed", True),
    ("limite", "doublon", False), ("limite", "ignore", False),
])
def test_jamais_repris(banc, motif, resultat, envoi):
    conclure(le_job(film(banc), dans_la_liste=True), motif, resultat=resultat, envoi=envoi)
    assert banc.cycle() == []


def test_cinq_reprises_au_plus_gardees_en_base_puis_remises_a_zero(banc):
    chemin = film(banc)
    conclure(le_job(chemin), "tmdb")
    for n in range(1, 6):
        assert banc.cycle() == ["Heat.1995"]
        conclure(le_job(chemin), "tmdb")
        assert ligne(chemin)["reprises"] == n
    assert banc.cycle() == []
    conclure(le_job(chemin), "categorie")
    assert ligne(chemin)["reprises"] is None
    conclure(le_job(chemin), "tmdb")
    assert banc.cycle() == ["Heat.1995"]


def test_attente_demandee_respectee(banc, monkeypatch):
    conclure(le_job(film(banc)), "en_cours", attendre=600)
    assert banc.cycle() == []
    plus_tard = time.time() + 601
    monkeypatch.setattr(time, "time", lambda: plus_tard)
    assert banc.cycle() == ["Heat.1995"]


@pytest.mark.parametrize("ou", ["en_file", "en_cours"])
def test_pas_double(banc, ou):
    chemin = film(banc)
    conclure(le_job(chemin), "tmdb")
    if ou == "en_file":
        banc.en_file = {"j": {"path": chemin}}
    else:
        le_job(chemin, dans_la_liste=True)
    assert banc.cycle() == []


def test_doublons_recontroles_sans_memoire(banc, monkeypatch):
    from core import duplicate
    vides = []
    monkeypatch.setattr(duplicate, "vider_memoire", lambda: vides.append(1))
    conclure(le_job(film(banc)), "tmdb")
    banc.doublons = {f"Heat.1995.{_Q}.mkv"}
    assert banc.cycle() == [] and vides and banc.controles


def test_collection_seuls_les_films_refuses_repartent(banc):
    films = banc.collection("Saga.Pack", f"Heat.1995.{_Q}", f"Ronin.1998.{_Q}")
    banc.tmdb.ajouter(1, "Heat", 1995)
    banc.tmdb.ajouter(2, "Ronin", 1998)
    conclure(le_job(films[0]), "", resultat="en_seed", envoi=True)
    conclure(le_job(films[1]), "tmdb")
    assert banc.cycle() == ["Ronin.1998"]


def test_pack_saison_non_lance_apres_un_refus_temporaire(banc):
    dossier = banc.source / "Serie.S01"
    dossier.mkdir()
    episode = dossier / "Serie.S01E01.mkv"
    episode.write_bytes(b"x")
    j = le_job(str(dossier), type="season", episode_upload=str(episode))
    conclure(j, "limite", chemin=str(episode))
    assert (ligne(str(dossier))["outcome"], ligne(str(dossier))["motif"]) == ("erreur", "limite")


@pytest.mark.parametrize("motif", ["cle", "banni", "droits", "ip", "quota", "maintenance", "limite"])
def test_la_serie_s_arrete(banc, motif):
    from core import autoscan, job
    a, b, c = (film(banc, n) for n in ("Heat.1995", "Ronin.1998", "Alien.1979"))
    premier = le_job(a, dans_la_liste=True)
    suivant = le_job(b, dans_la_liste=True)
    a_la_main = le_job(c, auto=False, dans_la_liste=True)
    banc.en_file = {suivant.id: suivant.item, a_la_main.id: a_la_main.item}
    conclure(premier, motif)
    assert suivant.id not in job._jobs and suivant.id not in banc.en_file
    assert a_la_main.id in job._jobs and a_la_main.status == "pending"
    assert ligne(b) is None
    assert ("jobs_cleared", {"ids": [suivant.id]}) in banc.evenements
    assert autoscan.get_status()["arret"]["motif"] == motif


def test_un_job_a_la_main_n_arrete_rien(banc):
    from core import autoscan, job
    suivant = le_job(film(banc, "Ronin.1998"), dans_la_liste=True)
    conclure(le_job(film(banc), auto=False, dans_la_liste=True), "cle")
    assert suivant.id in job._jobs and autoscan.get_status()["arret"] is None


@pytest.mark.parametrize("repare", ["reglages", "envoi_reussi", "redemarrage"])
def test_arret_bloquant_jusqu_a_reparation(banc, monkeypatch, repare):
    from core import serie
    conclure(le_job(film(banc)), "cle")
    film(banc, "Ronin.1998")
    assert banc.cycle() == [] and banc.cycle() == []
    if repare == "reglages":
        banc.tracker["Gemini_APIKEY"] = "b"
    elif repare == "envoi_reussi":
        conclure(le_job(film(banc, "Alien.1979"), auto=False), "", resultat="en_seed", envoi=True)
    else:
        monkeypatch.setattr(serie, "_arret", None)
    assert banc.cycle() == ["Ronin.1998"]


def test_arret_temporaire_reprend_apres_l_attente(banc, monkeypatch):
    from core import autoscan
    conclure(le_job(film(banc)), "limite", attendre=600)
    film(banc, "Ronin.1998")
    assert banc.cycle() == []
    plus_tard = time.time() + 601
    monkeypatch.setattr(time, "time", lambda: plus_tard)
    assert banc.cycle() == ["Heat.1995", "Ronin.1998"]
    assert autoscan.get_status()["arret"] is None


def test_arret_pendant_la_creation_des_jobs(banc, monkeypatch):
    from core import job, serie
    film(banc, "Heat.1995"), film(banc, "Ronin.1998")

    def ajouter(j, **_):
        banc.jobs.append(j.item)
        serie.arreter("limite")

    monkeypatch.setattr(job, "ajouter_job", ajouter)
    assert len(banc.cycle()) == 1


@pytest.mark.parametrize("motif", TEMPORAIRES)
def test_pas_de_relance_immediate(banc, motif):
    j = conclure(le_job(film(banc)), motif, resultat="erreur")
    assert not j.relancable()
    # À la main, jamais repris par l'envoi automatique : l'option de relance reste valable
    assert conclure(le_job(film(banc), auto=False), motif, resultat="erreur").relancable()


def test_relance_immediate_inchangee_sinon(banc):
    assert conclure(le_job(film(banc)), "", resultat="erreur").relancable()


def test_la_page_ne_peut_pas_marquer_un_job_automatique():
    source = (ICI.parents[1] / "routes" / "jobs.py").read_text(encoding="utf-8")
    assert source.count('pop("auto", None)') == 2


@pytest.mark.parametrize("auto, n, attendu", [
    (True, 0, {"n": 1, "max": 5}), (True, 5, {"n": 5, "max": 5, "finie": True}), (False, 0, None), (True, None, None),
])
def test_historique_dit_le_prochain_essai(banc, monkeypatch, auto, n, attendu):
    from routes import history
    banc.reglages.update(auto_scan={"enabled": auto})
    monkeypatch.setattr(history, "load_web_config", lambda: banc.reglages)
    assert history._reprise({"outcome": "erreur", "motif": "limite", "reprises": n}) == attendu
    assert history._reprise({"outcome": "incertain", "motif": "limite", "reprises": n}) is None


def test_textes_dans_les_5_langues():
    static = ICI.parents[1] / "static"
    assert "repriseHtml(r.reprise)" in (static.parent / "templates" / "history.html").read_text("utf-8")
    base = (static / "js" / "dashboard.js").read_text("utf-8")
    assert 'socket.on("auto_scan_arret"' in base
    for langue in ("fr", "en", "es", "it", "de"):
        textes = json.loads((static / "locales" / f"{langue}.json").read_text("utf-8"))
        for cle in ("jobs.auto.arret", "jobs.auto.reprise_bloque", "jobs.auto.reprise_cycle",
                    "outcome.reprise.prochaine", "outcome.reprise.finie"):
            assert textes[cle]
