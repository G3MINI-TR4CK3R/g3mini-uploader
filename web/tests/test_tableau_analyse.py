"""Tableau d'analyse : doublons écartés, case du haut, « Afficher l'historique »."""
import json
import re
from pathlib import Path
from unittest.mock import patch

import pytest

from core.scanner import scan_source

WEB = Path(__file__).resolve().parents[1]
REGLES = {"complete_or_season": {"enabled": True, "require_valid_tag": False}}


def _js(nom):
    return re.sub(r"^\s*//.*$", "", (WEB / "static" / "js" / nom).read_text(encoding="utf-8"), flags=re.M)


def _fonction(source, nom):
    m = re.search(rf"^(?:async )?function {nom}\(.*?^}}$", source, re.S | re.M)
    assert m, nom
    return m[0]


@pytest.fixture()
def dossier(tmp_path):
    """Une saison et un film déjà envoyés, un film nouveau, le tout dans des sous-dossiers."""
    saison = tmp_path / "Series" / "Station.Boreale.S02.1080p.WEB.H264-DEMO"
    ancien = tmp_path / "Films" / "Sintel.2010.1080p.WEB.H264-DEMO"
    nouveau = tmp_path / "Films" / "Spring.2019.1080p.WEB.H264-DEMO"
    for f in (saison / "Station.Boreale.S02E01.1080p.WEB.H264-DEMO.mkv",
              ancien / "film.mkv", nouveau / "film.mkv"):
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_bytes(b"x")
    return tmp_path, {str(saison), str(ancien)}, str(nouveau)


def _statuts(items):
    return {i["path"]: i["status"] for i in items}


def test_un_pack_de_l_historique_n_est_pas_ouvert(dossier):
    """Ouvert, il proposait à l'envoi les épisodes d'une saison déjà envoyée."""
    racine, histo, nouveau = dossier
    pack = next(p for p in histo if "S02" in p)
    with patch("core.scanner.db_history_paths_set", return_value=histo):
        items, err, _ = scan_source(str(Path(pack).parent), [], REGLES, include_history=True, recursive=True)
    assert err is None
    assert _statuts(items) == {pack: "history"}


@pytest.fixture()
def client(dossier):
    from flask import Flask
    from routes import jobs
    racine, histo, _ = dossier
    cfg = {"source_folder": str(racine), "recursive_scan": True, "rules": REGLES}
    app = Flask("t")
    app.register_blueprint(jobs.bp)
    with patch.object(jobs, "load_web_config", return_value=cfg), \
            patch.object(jobs, "tags_d_analyse", return_value=[]), \
            patch("core.scanner.db_history_paths_set", return_value=histo):
        yield app.test_client()


@pytest.mark.parametrize("precise", [True, False])
def test_historique_du_dossier(client, dossier, precise):
    racine, histo, _ = dossier
    r = client.get("/api/scan/history", query_string={"folder": str(racine)} if precise else {})
    assert r.status_code == 200
    assert _statuts(r.get_json()["items"]) == {p: "history" for p in histo}


def test_historique_dossier_absent(client):
    r = client.get("/api/scan/history?folder=/absent/x")
    assert (r.status_code, "items" in r.get_json()) == (404, False)


def test_doublons_ranges_seulement_apres_la_creation():
    source = _js("dashboard-jobs.js")
    assert "skip-duplicates" not in _fonction(source, "startJobs")
    assert "_rangerDoublonsCertains" not in _fonction(source, "startJobs")
    creation = _fonction(source, "_doStartJobs")
    arret = creation.index("if (!created.length)")
    assert "return" in creation[arret:creation.index("\n", arret)]
    assert creation.rindex("envoyer(") < arret < creation.index("scanItems = []")
    assert arret < creation.index("_rangerDoublonsCertains(")
    assert "if (!r.ok) throw" in creation


def test_doublon_incertain_jamais_range_au_demarrage():
    source = _js("dashboard-jobs.js")
    releve = re.search(r"_verifyEcartes = scanItems\.filter\((.*)\);", _fonction(source, "startJobs"))[1]
    assert 'i.status === "duplicate"' in releve and "duplicate_ask" not in releve
    assert "_retenirChoix();" in _fonction(source, "startJobs")
    # Relevé avec la sélection : une analyse peut remplacer le tableau pendant la fenêtre
    assert "scanItems.filter" not in _fonction(source, "_doStartJobs")


def test_choix_oublie_si_le_statut_change():
    """Une ligne cochée, masquée par un filtre puis devenue doublon, ne doit pas revenir cochée."""
    source = _js("dashboard-scan.js")
    assert "c.status === item.status &&" in _fonction(source, "_choixPour")
    assert "_choixPour(item) ??" in _fonction(source, "_buildRows")


def test_case_du_haut_suit_les_lignes():
    source = _js("dashboard-scan.js")
    rendu = _fonction(source, "renderPreview")
    # tableau vide après filtre, premières lignes, lignes suivantes, tableau court
    assert rendu.count("_majCaseDuHaut()") == 4
    assert rendu.index("_retenirChoix()") < rendu.index("innerHTML")
    for nom in ("toggleAll", "_updateStartBtn"):
        assert "_majCaseDuHaut()" in _fonction(source, nom)
    assert "haut.indeterminate" in _fonction(source, "_majCaseDuHaut")
    assert re.search(r'addEventListener\("change".*?item-chk.*?_majCaseDuHaut\(\)', source, re.S)


def test_afficher_l_historique_le_demande():
    source = _js("dashboard-scan.js")
    assert "_chargerHistorique(true)" in _fonction(source, "toggleScanHistory")
    assert "/api/scan/history?folder=" in _fonction(source, "_chargerHistorique")
    accueil = (WEB / "templates" / "index.html").read_text(encoding="utf-8")
    assert re.search(r'id="chk-show-history" autocomplete="off"', accueil)
    # La case reste comme l'utilisateur l'a laissée
    assert "chk-show-history\").checked" not in _fonction(source, "_doScan")
    assert "hideScanHistory    = true" not in _fonction(source, "_doScan")


@pytest.mark.parametrize("langue", ["fr", "en", "es", "it", "de"])
def test_textes(langue):
    textes = json.loads((WEB / "static" / "locales" / f"{langue}.json").read_text(encoding="utf-8"))
    for cle in ("create_failed", "history_empty", "history_failed"):
        assert textes.get(f"jobs.toast.{cle}")
