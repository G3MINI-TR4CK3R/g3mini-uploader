# -*- coding: utf-8 -*-
"""Tracker injoignable : l'analyse se termine, le disque reste lisible, l'inventaire est gardé."""
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(1, str(Path(__file__).resolve().parents[2]))

from core import conf, suivi  # noqa: E402
from core import gemini_inventory as inv  # noqa: E402
from test_gros_dossiers import analyses  # noqa: E402,F401

ANCIEN = {"username": "u", "total_fetched": 2, "last_checked_at": "2020-01-01T00:00:00",
          "torrents_list": [{"name": "A"}, {"name": "B"}]}


def _sortir(*a, **k):
    sys.exit(1)     # ce que fait la CLI quand la connexion échoue


@pytest.fixture()
def tracker(monkeypatch):
    """Inventaire enregistré, et un tracker dont chaque page est réglable."""
    pages = SimpleNamespace(premiere=_sortir, suivante=_sortir, etat=dict(ANCIEN), ecrits=[])
    objet = SimpleNamespace(
        get_by_uploader=lambda username: pages.premiere(),
        tracker=SimpleNamespace(params={}, next=lambda url: pages.suivante()))
    monkeypatch.setitem(sys.modules, "unit3dup.torrent", SimpleNamespace(Torrent=lambda tracker_name: objet))
    faux = SimpleNamespace(Unit3d=lambda **k: None)
    monkeypatch.setitem(sys.modules, "unit3dup.pvtTracker", faux)
    monkeypatch.setattr(inv, "charger_cli", lambda: None)
    monkeypatch.setattr(inv, "default_tracker_name", lambda: "gemini")
    monkeypatch.setattr(inv, "load_unit3dbot", lambda: {"TRACKER_CONFIG": {"Gemini_USERNAME": "u"}})
    monkeypatch.setattr(inv, "load_web_config", conf._web_defaults)
    monkeypatch.setattr(inv, "_load_state", lambda: dict(pages.etat))
    monkeypatch.setattr(inv, "_save_state", pages.ecrits.append)
    monkeypatch.setattr(inv, "_emit", lambda *a: None)
    monkeypatch.setattr(inv, "time", SimpleNamespace(time=time.time, sleep=lambda s: None))
    return pages


def _page_une():
    return {"data": [{"id": 1, "attributes": {"name": "A"}}], "links": {"next": "http://tracker.invalid/2"}}


@pytest.mark.parametrize("premiere, suivante", [
    (_sortir, _sortir),
    (lambda: None, _sortir),        # réponse 403 ou 500 : la CLI rend None
    (_page_une, _sortir),
    (_page_une, lambda: None),
    (lambda: {"message": "erreur"}, _sortir),
])
def test_inventaire_mal_lu_garde_l_ancien(tracker, tmp_path, premiere, suivante):
    tracker.premiere, tracker.suivante = premiere, suivante
    with pytest.raises(inv.InventaireInterrompu):
        inv.sync_gemini_inventory(str(tmp_path), force=True)
    assert tracker.ecrits == []
    assert not inv._fetch_mutex.locked()


def test_inventaire_vide_reste_un_vrai_resultat(tracker, tmp_path):
    tracker.premiere = lambda: {"data": [], "links": {}}
    assert inv.sync_gemini_inventory(str(tmp_path), force=True) == (0, 0, False)
    assert tracker.ecrits[-1]["torrents_list"] == []


def _attendre(client, tache):
    for _ in range(500):
        etat = client.get(f"/api/scan/status/{tache}?depuis=0").get_json()
        if etat["status"] != "running":
            return etat
        time.sleep(0.01)
    pytest.fail("l'analyse tourne sans fin")


def _analyser(analyses, monkeypatch, tmp_path, **corps):
    jobs, client = analyses
    (tmp_path / "Film.2020.MULTi.VFF.1080p.WEB.H264-EQUIPE.mkv").write_bytes(b"0" * 100)

    def controler(items, *, rythme=None):
        rythme.echecs += len(items)
        return items, False, []

    monkeypatch.setattr(jobs.socketio, "emit", lambda *a, **k: None)
    monkeypatch.setattr(jobs, "load_web_config", conf._web_defaults)
    monkeypatch.setattr(jobs, "marquer_en_attente",
                        lambda items: [i.update(dup_non_verifie=True) for i in items])
    monkeypatch.setattr(jobs, "enrich_items_with_tmdb", lambda items, **k: items)
    monkeypatch.setattr(jobs, "apply_duplicate_checks", controler)
    tache = client.post("/api/scan", json={"source_folder": str(tmp_path), **corps}).get_json()["task_id"]
    return _attendre(client, tache)


@pytest.mark.parametrize("force, total", [(False, 2), (True, None)])   # None : pas « aucune correspondance »
def test_analyse_locale_gardee_et_non_verifiee(analyses, monkeypatch, tmp_path, tracker, force, total):
    fin = _analyser(analyses, monkeypatch, tmp_path, force_inventory=force)
    assert fin["status"] == "done" and fin["result"]["arret"] == "reseau"
    assert [(i["status"], i["dup_non_verifie"]) for i in fin["items"]] == [("pending", True)]
    assert len(fin["result"]["unchecked_paths"]) == 1
    assert fin["result"]["inventory_total"] == total


def test_page_suivante_muette_coupee(monkeypatch):
    from unit3dup import pvtTracker

    vus = []

    def muet(*a, **k):
        vus.append(k.get("timeout"))
        raise pvtTracker.requests.exceptions.ReadTimeout("muet")

    monkeypatch.setattr(pvtTracker.requests, "get", muet)
    with pytest.raises(pvtTracker.requests.exceptions.ReadTimeout):
        pvtTracker.Unit3d(tracker_name="gemini").next(url="http://tracker.invalid/2")
    assert vus and all(vus)


def test_une_sortie_de_la_cli_finit_l_analyse(analyses, monkeypatch, tmp_path):
    monkeypatch.setattr(analyses[0], "sync_gemini_inventory", _sortir)
    assert _analyser(analyses, monkeypatch, tmp_path)["status"] == "error"


@pytest.mark.parametrize("reussites, echecs, attendu", [(0, 3, "reseau"), (1, 2, ""), (0, 0, "")])
def test_petit_dossier_sans_aucune_reponse(reussites, echecs, attendu):
    lignes = suivi.Suivi()
    lignes.publier([{"id": str(i)} for i in range(3)])

    def controler(items, rythme):
        rythme.reussites += reussites
        rythme.echecs += echecs
        return items, False, []

    assert suivi.verifier(lignes, threading.Event(), controler) == attendu
