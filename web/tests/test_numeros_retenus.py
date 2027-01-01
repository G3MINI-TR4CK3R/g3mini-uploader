# -*- coding: utf-8 -*-
"""Numéro TMDB retenu par titre : donné à la main et accepté, jamais deviné."""
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

ICI = Path(__file__).resolve()
sys.path.insert(0, str(ICI.parent))
sys.path.insert(0, str(ICI.parents[1]))
sys.path.insert(0, str(ICI.parents[2]))

pytest.importorskip("pydantic")
pytest.importorskip("flask")

from core import db, numeros, tmdb_search  # noqa: E402
from test_auto_envoi import SAISONS, banc, envoyes, film, video  # noqa: E402,F401
from test_db import fresh_db  # noqa: E402,F401
from test_saisons_completes import FauxTMDB, auto, eps  # noqa: E402,F401

_FIN = "1080p.WEB.H264-BONNE.mkv"


def episode(n, titre="Feu.Roi", saison=1, **plus):
    return {"name": f"{titre}.S{saison:02}E{n:02}.{_FIN}", "path": f"/s/{titre}.S{saison:02}E{n:02}.{_FIN}",
            "type": "file", "season_num": saison, "episode_num": n, **plus}


def long_metrage(nom, **plus):
    return {"name": f"{nom}.{_FIN}", "path": f"/s/{nom}.{_FIN}", "type": "file", **plus}


def accepte(numero, outcome="en_seed"):
    return [{"outcome": outcome, "tmdb_id": numero}]


def refuse(numero):
    return [{"outcome": "refuse", "tmdb_id": numero, "motif": numeros.REFUS_TITRE}]


@pytest.fixture()
def retenus(monkeypatch):
    etats = {}
    monkeypatch.setattr(db, "db_state_get", lambda cle: json.loads(json.dumps(etats.get(cle, {}))))
    monkeypatch.setattr(db, "db_state_set", lambda cle, etat: etats.update({cle: etat}))
    return etats


def numero(item):
    trouve = numeros.pour(item)
    return trouve and trouve["id"]


# ── Ce qui est retenu ────────────────────────────────────────────────────────

@pytest.mark.parametrize("outcome", ["en_seed", "pas_en_seed"])
def test_saisi_et_accepte_vaut_pour_toute_la_serie(retenus, outcome):
    numeros.suivre(episode(1, tmdb_id=42, tmdb_saisi=42), accepte(42, outcome))
    assert numero(episode(2)) == numero(episode(1, saison=2)) == 42
    assert numero({"name": "Feu.Roi.S03.1080p.WEB.H264-AMIE", "path": "/x", "type": "season"}) == 42
    assert numero(episode(1, "Feu.Reine")) is None
    assert numero(long_metrage("Feu.Roi.2020")) is None      # un film du même titre


@pytest.mark.parametrize("item, releases", [
    (episode(1, tmdb_id=42), accepte(42)),                              # deviné
    (episode(1, tmdb_id=42, tmdb_modifie=True), accepte(42)),
    (episode(1, tmdb_saisi=42), accepte(43)),                           # un autre est parti
    (episode(1, tmdb_saisi=True), accepte(1)),
    (episode(1, tmdb_saisi="42"), accepte(42)),
    *((episode(1, tmdb_saisi=42), accepte(42, o))
      for o in ("incertain", "refuse", "erreur", "ignore", "doublon", "a_confirmer", "inconnu")),
    (episode(1, tmdb_saisi=42), []),
    ({**episode(1, tmdb_saisi=42), "type": "collection"}, accepte(42)),
    ({**episode(1, tmdb_saisi=42), "name": f"S01E01.{_FIN}"}, accepte(42)),     # sans titre
    # Envoyé comme épisode, ce que le nom sur le disque ne dit pas
    (long_metrage("Feu.Roi.28", tmdb_saisi=42, custom_name="Feu.Roi.S01E28.1080p.WEB.H264-BONNE"), accepte(42)),
])
def test_rien_n_est_retenu(retenus, item, releases):
    numeros.suivre(item, releases)
    assert retenus == {}


def test_le_nouveau_remplace_l_ancien(retenus):
    numeros.suivre(episode(1, tmdb_saisi=42), accepte(42))
    numeros.suivre(episode(2, tmdb_saisi=43), accepte(43))
    assert [e["id"] for e in numeros.liste()] == [43]


def test_meme_titre_annees_differentes(retenus):
    numeros.suivre(long_metrage("Dune.1984", tmdb_saisi=1), accepte(1))
    assert numero(long_metrage("Dune.1984.REMUX")) == 1
    assert numero(long_metrage("Dune.2021")) is None
    assert numero(long_metrage("Dune")) is None          # laquelle ?
    numeros.suivre(long_metrage("Dune", tmdb_saisi=2), accepte(2))      # « Dune.3D » s'y confondrait
    assert len(numeros.liste()) == 1
    numeros.suivre(episode(1, "Kin.2021", tmdb_saisi=3), accepte(3))
    assert numero(episode(1, "Kin")) is None
    numeros.suivre(episode(1, "Kin", tmdb_saisi=4), accepte(4))
    assert numero(episode(2, "Kin")) is None             # deux séries connues à ce titre
    assert numero(episode(2, "Kin.2021")) == 3


def test_numero_ecrit_dans_le_nom(retenus):
    numeros.suivre(episode(1, tmdb_saisi=42), accepte(42))
    assert numero({**episode(2), "name": f"Feu.Roi.{{tmdb-42}}.S01E02.{_FIN}"}) == 42
    assert numero({**episode(2), "name": f"Feu.Roi.{{tmdb-7}}.S01E02.{_FIN}"}) is None


def test_refus_du_titre_suspend_jusqu_a_un_nouveau_numero(retenus):
    numeros.suivre(episode(1, tmdb_saisi=42), accepte(42))
    numeros.suivre(episode(2, tmdb_saisi=7), refuse(7))      # un autre numéro : rien à voir
    assert numero(episode(3)) == 42
    numeros.suivre(episode(3, tmdb_id=42), refuse(42))
    assert numero(episode(4)) is None and numeros.liste()[0]["suspendu"] is True
    numeros.suivre(episode(4, tmdb_saisi=42), accepte(42))
    assert numero(episode(5)) == 42


def test_oublier(retenus):
    numeros.suivre(episode(1, tmdb_saisi=42), accepte(42))
    avant = numeros.generation
    cle = numeros.liste()[0]["cle"]
    assert numeros.oublier(cle) and not numeros.oublier(cle)
    assert numero(episode(2)) is None and numeros.generation > avant


def test_routes(retenus):
    from flask import Flask
    from routes import settings
    app = Flask("banc")
    app.register_blueprint(settings.bp)
    client = app.test_client()
    numeros.suivre(episode(1, tmdb_saisi=42), accepte(42))
    ligne, = client.get("/api/tmdb/numeros").get_json()["numeros"]
    assert (ligne["id"], ligne["titre"], ligne["genre"]) == (42, "Feu Roi", "tv")
    for corps in ([], {}, {"cle": 3}, {"cle": "absente"}):
        assert client.delete("/api/tmdb/numeros", json=corps).status_code == 404
    assert client.delete("/api/tmdb/numeros", json={"cle": ligne["cle"]}).status_code == 200
    assert client.get("/api/tmdb/numeros").get_json() == {"numeros": []}


# ── Job : console, conclusion, vérification plus tard ────────────────────────

def test_numero_tape_dans_la_console(monkeypatch):
    from core.job import Job
    job = Job({"id": "a", **episode(1)}, "unit3dup", False)
    job.status, job._proc = "running", SimpleNamespace(poll=lambda: None)
    job.send_stdin("42")                    # renvoyé tout seul par la page
    job.send_stdin("c", saisi=True)
    assert "tmdb_saisi" not in job.item
    job.send_stdin("42", saisi=True)
    assert job.item["tmdb_saisi"] == 42


def test_un_incertain_retrouve_en_ligne_est_retenu(retenus, monkeypatch):
    from core import job as jobs, verifications
    gardes = {}
    monkeypatch.setattr(db, "db_verification_ajouter", lambda p, j, data, quand: gardes.update({p: data}))
    monkeypatch.setattr(jobs, "_fire_webhook", lambda j: None)
    monkeypatch.setattr(db, "db_history_du_job", lambda j: [])
    item = episode(1, tmdb_saisi=42)
    release = {"path": item["path"], "run": 0, "name": item["name"], "display_name": "", "tmdb_id": 42,
               "outcome": "incertain", "fiche": {"nom_envoye": "x"}}
    job = SimpleNamespace(id="j", item=item, releases=[release], runs={}, status="error", interrompu=False,
                          started_at="", ended_at="", resultat_du_chemin=lambda p: ("incertain", "", ""))
    verifications.ajouter(job, [item["path"]])
    ligne = {"path": item["path"], "job_id": "j", "data": json.loads(json.dumps(gardes[item["path"]]))}
    verifications._conclure(ligne, "incertain", "incertain", "", None)
    assert retenus == {}
    verifications._conclure(ligne, "en_seed", "en_seed", "", "9")
    assert numero(episode(2)) == 42


# ── Analyse ──────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("panne", [False, True])
def test_l_analyse_prend_le_numero_retenu(retenus, monkeypatch, panne):
    numeros.suivre(episode(1, tmdb_saisi=42), accepte(42))
    appels = []

    def get(url, **k):
        appels.append(url.split("/3/")[1])
        if panne:
            raise OSError("panne")
        return SimpleNamespace(status_code=200, raise_for_status=lambda: None, json=lambda: {
            "name": "Le Roi du feu", "first_air_date": "2025-01-01", "origin_country": ["CN"], "genres": []})
    monkeypatch.setattr(tmdb_search.requests, "get", get)
    monkeypatch.setattr(tmdb_search, "_tmdb_auth", lambda: ({"x": "y"}, {}))
    monkeypatch.setattr(tmdb_search, "search_tmdb_item", lambda *a, **k: {"tmdb_id": 9, "tmdb_title": "Autre"})
    lignes = [episode(2, status="pending"), episode(1, "Autre", status="pending"),
              episode(3, status="pending", tmdb_id=5)]
    a, b, c = tmdb_search.enrich_items_with_tmdb(lignes)
    assert a["tmdb_id"] == 42 and a["tmdb_retenu"] is True and appels == ["tv/42"]
    assert a["tmdb_title"] == ("" if panne else "Le Roi du feu")
    assert b["tmdb_id"] == 9 and "tmdb_retenu" not in b
    assert c["tmdb_id"] == 5 and "tmdb_retenu" not in c     # déjà donné sur la ligne


# ── Envoi automatique ────────────────────────────────────────────────────────

def test_l_envoi_automatique_part_avec_le_numero(banc):  # noqa: F811
    numeros.suivre(episode(1, tmdb_saisi=42), accepte(42))
    video(banc, f"Feu.Roi.S01E02.{_FIN}")
    film(banc, "Heat.1995")
    envoyes(banc)
    assert {Path(j["path"]).name[:7]: j.get("tmdb_id") for j in banc.jobs} == {"Feu.Roi": 42, "Heat.19": None}
    controle = [i for lot in banc.controles for i in lot if i["name"].startswith("Feu")]
    assert [i["tmdb_id"] for i in controle] == [42]


def test_une_ignoree_repart_une_fois_le_numero_connu(banc):  # noqa: F811
    chemin = video(banc, f"Feu.Roi.S01E02.{_FIN}")
    banc.historique.add(chemin)
    banc.ignorees[chemin] = 0
    # Une release masquée par l'historique ne serait pas dans l'analyse
    assert repris(banc, chemin) == []
    numeros.suivre(episode(1, tmdb_saisi=42), accepte(42))
    assert repris(banc, chemin) == [chemin]
    banc.ignorees[chemin] = 42              # ignorée malgré ce numéro : pas en boucle
    assert repris(banc, chemin) == []
    numeros.suivre(episode(1, tmdb_saisi=43), accepte(43))
    assert repris(banc, chemin) == [chemin]


def repris(banc, chemin):  # noqa: F811
    return [i["path"] for i in banc.autoscan._jamais_tentes([{**episode(2), "path": chemin}])]


def test_un_envoi_parti_ou_en_file_n_est_jamais_repris(banc):  # noqa: F811
    from core.job import Job, _jobs
    chemin = video(banc, f"Feu.Roi.S01E02.{_FIN}")
    numeros.suivre(episode(1, tmdb_saisi=42), accepte(42))
    banc.historique.add(chemin)             # parti, incertain ou refusé : pas dans « ignorées »
    assert repris(banc, chemin) == []
    banc.ignorees[chemin] = 0
    job = Job({**episode(2), "id": "en-memoire", "path": chemin}, "unit3dup", False)
    _jobs[job.id] = job
    for statut, parti, attendu in (("pending", False, []), ("running", False, []), ("cancelled", False, []),
                                   ("error", True, []), ("error", False, [chemin])):
        job.status, job._envoi = statut, parti
        assert repris(banc, chemin) == attendu, statut
    banc.en_file["x"] = {"path": chemin}
    assert repris(banc, chemin) == []


def test_ignorees_lues_dans_l_historique(fresh_db):  # noqa: F811
    def ligne(outcome, detail):
        return {"type": "file", "tag": "", "processed_at": "2026-12-28T10:00:00", "status": "error", "job_id": "j",
                "source": None, "tracker_id": None, "outcome": outcome, "detail": detail}
    faute = "envoi automatique : numéro TMDB introuvable, rien n'est parti"
    fresh_db.db_record_job_history({
        "/a": ligne("ignore", faute), "/b": ligne("ignore", "TMDB absent"),
        "/c": ligne("incertain", faute), "/d": ligne("refuse", faute), "/e": ligne("en_seed", faute)})
    fresh_db.db_record_job_history({"/c": ligne("ignore", faute)})      # incertain : le reste
    assert fresh_db.db_history_sans_numero() == {"/a": 0}
    fresh_db.db_record_job_history({"/a": {**ligne("ignore", faute), "tmdb_id": 42}})
    assert fresh_db.db_history_sans_numero() == {"/a": 42}
    # Reprise annulée par l'utilisateur : plus jamais, même une fois le job retiré de la liste
    fresh_db.db_history_ne_plus_reprendre(["/a", "/d"])
    assert fresh_db.db_history_sans_numero() == {} and fresh_db.db_history_reprises() == set()


def test_un_numero_retenu_ne_leve_pas_la_pause_apres_un_429(banc, monkeypatch):  # noqa: F811
    import time
    film(banc, "Heat.1995")
    banc.cycle()
    monkeypatch.setattr(banc.autoscan, "_pause", time.monotonic() + 60)
    banc.autoscan._juges["/x"] = ((), 0)
    numeros.suivre(episode(1, tmdb_saisi=42), accepte(42))
    assert envoyes(banc) == []
    assert banc.autoscan._juges == {}


def test_saison_jugee_sur_la_serie_retenue(auto):  # noqa: F811
    auto.series.series[42] = ("Sans rapport", 2020, {1: eps(2)}, "CN")
    for n in (1, 2):
        video(auto, f"Feu.Roi.S01.1080p.WEB.H264-BONNE/Feu.Roi.S01E0{n}.{_FIN}")
    assert envoyes(auto) == []              # la recherche par titre ne trouve rien
    numeros.suivre(episode(1, saison=2, tmdb_saisi=42), accepte(42))
    assert envoyes(auto) == ["Feu.Roi.S01"] and auto.jobs[0]["tmdb_id"] == 42


# ── Page ─────────────────────────────────────────────────────────────────────

JS = ICI.parents[1] / "static" / "js"


def test_la_page_ne_dit_saisi_que_ce_qui_l_est():
    scan = (JS / "dashboard-scan.js").read_text(encoding="utf-8")
    console = (JS / "dashboard-console.js").read_text(encoding="utf-8")
    assert "if (id !== (item.tmdb_id || 0)) _scanTmdbChanged(itemId, rawId);" in scan
    assert scan.count("item.tmdb_saisi ") == 1
    assert "postJobStdin(jobId, text, true)" in console.split("async function sendStdinEl")[1]
    assert "postJobStdin(jobId, text);" in console.split("function autoSendTmdb")[1].split("\n}")[0]


def test_l_auto_scan_garde_les_saisies():
    page = (JS / "dashboard.js").read_text(encoding="utf-8")
    assert "scanItems = _garderSaisies(data.items);" in page and "scanItems = data.items;" not in page
