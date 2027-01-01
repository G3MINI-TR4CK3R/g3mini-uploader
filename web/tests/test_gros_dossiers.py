"""Gros dossiers : attente du résultat, échecs visibles, releases non vérifiées."""
import json
import re
import sys
import time
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

sys.path.insert(0, str(Path(__file__).parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import faux_services as banc  # noqa: E402
import banc_envoi  # noqa: E402
from banc_dashboard import Dashboard  # noqa: E402
from core import duplicate as dup  # noqa: E402

WEB = Path(__file__).resolve().parents[1]


def _js(nom):
    return re.sub(r"^\s*//.*$", "", (WEB / "static" / "js" / nom).read_text(encoding="utf-8"), flags=re.M)


def _fonction(source, nom):
    m = re.search(rf"^(?:async )?function {nom}\(.*?^}}$", source, re.S | re.M)
    assert m, nom
    return m[0]


# ── Page ─────────────────────────────────────────────────────────────────────

def test_attente_sans_limite_fixe_une_demande_a_la_fois():
    attente = _fonction(_js("dashboard-scan.js"), "_waitForScanResult")
    assert "setInterval" not in attente and "reject" not in attente
    # Seul le silence du serveur fait abandonner
    assert "premierEchec = repondu ? 0 : premierEchec || Date.now();" in attente
    assert "Date.now() - premierEchec > _SCAN_SILENCE_MS" in attente
    assert "if (enCours) rappel = true;" in attente


def test_abandon_avant_l_identifiant_et_noms_limites():
    source = _js("dashboard-scan.js")
    abandon = _fonction(source, "_abandonnerScan")
    # _finSuivi rend ses boutons, dont « Analyser »
    assert "return" not in abandon and "_finSuivi();" in abandon
    assert "btn-scan" in _fonction(source, "_boutonsAnalyse")
    assert "/api/scan/${init.task_id}/cancel" in _fonction(source, "_doScan")
    # Plus de décompte côté page : la tâche attend elle-même la fin d'une limite
    assert "_startRateLimitCooldown" not in source


def test_une_seule_connexion():
    source = _js("dashboard.js")
    assert "!socket.connected) socket.connect()" not in source
    assert source.count("if (!socket.active) socket.connect();") == 4


def test_echec_vide_le_tableau_et_reste_affiche():
    source = _js("dashboard-scan.js")
    echec = _fonction(source, "_echecScan")
    for attendu in ("scanItems = []", "clearScanCache(", "_afficherEchec(message, reglage)"):
        assert attendu in echec
    analyse, suivi = _fonction(source, "_doScan"), _fonction(source, "_suivreAnalyse")
    assert "_echecScan(" in analyse and "_echecScan(" in suivi
    assert "scan.echec.vide" in _fonction(source, "_bilanScan")
    # Annulation, refus et lignes déjà reçues : le tableau du même dossier reste
    assert "_arretScan(" in analyse
    assert "arretee || affiche || analyse.reprise) _arretScan(" in suivi
    assert "_dossierTableau !== _currentScanFolder" in _fonction(source, "_arretScan")
    assert "setScanCacheWithServer(" in _fonction(source, "_arretScan")
    assert "gen !== _scanGen" in analyse
    assert "_abandonnerScan();" in _fonction(_js("dashboard.js"), "_switchFolder")
    assert 'id="scan-echec"' in (WEB / "templates" / "index.html").read_text(encoding="utf-8")


def test_non_verifie_jamais_coche_en_masse():
    source = _js("dashboard-scan.js")
    assert "!item.dup_non_verifie;" in _fonction(source, "_buildRows")
    for nom in ("toggleAll", "_selectByStatus", "_selectByType", "_invertSelection"):
        assert "dup_non_verifie" in _fonction(source, nom), nom
    assert "data-non-verifie" in _fonction(source, "_horsMasse")
    assert "!c.coche || c.nv === !!item.dup_non_verifie" in _fonction(source, "_choixPour")
    assert "c.checked !== c.defaultChecked" in _fonction(source, "_retenirChoix")
    assert "item.dup_non_verifie = true" in _fonction(source, "_scanTypeChanged")
    assert "!!upd.dup_non_verifie" in _fonction(source, "recheckTmdb")
    assert "jobs.confirm.upload_unverified" in _fonction(_js("dashboard-jobs.js"), "startJobs")


@pytest.mark.parametrize("langue", ["fr", "en", "es", "it", "de"])
def test_textes(langue):
    textes = json.loads((WEB / "static" / "locales" / f"{langue}.json").read_text(encoding="utf-8"))
    for cle in ("jobs.badge.unverified", "jobs.badge.unverified_hint", "jobs.confirm.upload_unverified",
                "jobs.summary_unverified", "scan.echec.erreur", "scan.echec.injoignable",
                "scan.echec.redemarrage", "scan.echec.vide"):
        assert textes.get(cle), cle


# ── Résultat d'analyse ───────────────────────────────────────────────────────

@pytest.fixture()
def analyses():
    from flask import Flask
    from routes import jobs
    app = Flask("t")
    app.register_blueprint(jobs.bp)
    jobs._scan_tasks.clear()
    yield jobs, app.test_client()
    jobs._scan_tasks.clear()


def _finie(jobs, task_id):
    jobs._scan_tasks[task_id] = {"status": "running", "result": None, "error": None}
    jobs._finir_analyse(task_id, "done", result={"items": [task_id]})


def test_resultat_relisible(analyses):
    """Une réponse arrivée trop tard ne doit pas faire lire « not_found » ensuite."""
    jobs, client = analyses
    _finie(jobs, "a")
    for _ in range(2):
        assert client.get("/api/scan/status/a").get_json() == {"status": "done", "result": {"items": ["a"]}}


def test_resultats_bornes(analyses):
    jobs, client = analyses
    jobs._scan_tasks["encours"] = {"status": "running"}
    for nom in "abcd":
        _finie(jobs, nom)
    assert sorted(jobs._scan_tasks) == ["b", "c", "d", "encours"]
    jobs._scan_tasks["d"]["fin"] -= jobs._SCAN_GARDE_SEC + 1
    assert client.get("/api/scan/status/d").status_code == 404
    assert client.get("/api/scan/status/encours").get_json() == {"status": "running"}


def test_erreur_sans_texte_d_exception(analyses):
    jobs, client = analyses
    panne = RuntimeError("https://tracker.invalid/?api_token=SECRET")
    with patch.object(jobs, "sync_gemini_inventory", side_effect=panne), \
            patch.object(jobs.socketio, "emit") as emit, \
            patch.object(jobs, "load_web_config", return_value={"source_folder": "/x"}):
        tache = client.post("/api/scan", json={}).get_json()["task_id"]
        for _ in range(200):
            etat = client.get(f"/api/scan/status/{tache}").get_json()
            if etat["status"] != "running":
                break
            time.sleep(0.02)
    assert etat == {"status": "error", "error": "RuntimeError"}
    assert "SECRET" not in str(emit.call_args_list)


# ── Releases non vérifiées ───────────────────────────────────────────────────

@pytest.fixture()
def controle(tmp_path, monkeypatch):
    """apply_duplicate_checks avec une base neuve et sans tracker réel."""
    import core.db as db
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "t.db")
    monkeypatch.setattr(db, "_db_existed", False)
    db.init_db()
    reglages = MagicMock()
    reglages.user_preferences.DUPLICATE_ON = True
    reglages.user_preferences.SIZE_TH = 10
    faux = {"common.settings": MagicMock(), "unit3dup": MagicMock(config_settings=reglages)}
    with patch.dict(sys.modules, faux), \
            patch.object(dup, "charger_cli"), \
            patch.object(dup, "default_tracker_name", return_value="gemini"), \
            patch.object(dup, "_duplicate_cache_ttl_sec", return_value=3600):
        dup.vider_memoire()
        yield reglages
        dup.vider_memoire()


def _item(**champs):
    return {"id": "1", "path": "/m/Film", "name": "Film", "type": "file", "status": "pending", **champs}


@pytest.mark.parametrize("panne", [ConnectionError("x"), dup.RateLimitError("429")])
def test_recherche_par_nom_en_echec(controle, panne):
    with patch.object(dup, "gemini_duplicate_check", side_effect=panne):
        items, limite, restants = dup.apply_duplicate_checks([_item()])
    assert items[0]["dup_non_verifie"] is True and items[0]["status"] == "pending"
    assert limite is isinstance(panne, dup.RateLimitError)
    assert restants == (["/m/Film"] if limite else [])
    # L'erreur n'est pas rangée : le contrôle suivant interroge à nouveau et retire la marque
    with patch.object(dup, "gemini_duplicate_check", return_value=(False, None)) as demande:
        items, _, _ = dup.apply_duplicate_checks(items)
    assert demande.called and "dup_non_verifie" not in items[0]


def test_dossier_dont_une_video_grossit_est_redemande(controle, tmp_path):
    video = tmp_path / "Show.S01" / "Show.S01E01.mkv"
    video.parent.mkdir()
    video.write_bytes(b"x")
    item = _item(path=str(video.parent), type="season")
    with patch.object(dup, "gemini_duplicate_check", return_value=(False, None)) as demande:
        dup.apply_duplicate_checks([dict(item)])
        dup.vider_memoire()
        dup.apply_duplicate_checks([dict(item)])
        assert demande.call_count == 1          # cache SQLite, rien n'a changé
        video.write_bytes(b"xx" * 50)
        dup.apply_duplicate_checks([dict(item)])
        assert demande.call_count == 2


@pytest.mark.parametrize("envoi", (True, False))
def test_un_envoi_fait_oublier_les_recherches(monkeypatch, envoi):
    from core import job as module
    for nom in ("save_job_transcript", "remove_from_queue_state", "_fire_webhook"):
        monkeypatch.setattr(module, nom, lambda *a, **k: None)
    monkeypatch.setattr(module.resultats, "effacer", lambda *a: None)
    travail = module.Job(_item(), "unit3dup", False)
    travail._envoi = envoi
    dup._se_souvenir(("nom", "k"), (False, None))
    travail._finalize()
    assert (dup._souvenir(("nom", "k")) is None) is envoi
    dup.vider_memoire()


def test_ancienne_erreur_en_cache_ignoree(controle):
    dup.store_duplicate_cache("/m/Film", "gemini", 0.0, False, {"error": "timeout"}, None)
    assert dup.lookup_duplicate_cache("/m/Film", "gemini", 0.0) is None


@pytest.mark.parametrize("panne", [ConnectionError("x"), dup.RateLimitError("429")])
def test_recherche_tmdb_en_echec(controle, panne):
    with patch.object(dup, "gemini_releases_for_tmdb_id", side_effect=panne), \
            patch.object(dup, "gemini_duplicate_check", return_value=(False, None)):
        items, limite, _ = dup.apply_duplicate_checks([_item(tmdb_id=7)])
    assert items[0]["dup_non_verifie"] is True
    assert limite is isinstance(panne, dup.RateLimitError)


def test_controle_partiel_pose_la_marque_sans_la_retirer(controle):
    with patch.object(dup, "gemini_releases_for_tmdb_id", side_effect=ConnectionError("x")):
        assert dup.apply_phase4_checks([_item(tmdb_id=7)])[0]["dup_non_verifie"] is True
    with patch.object(dup, "gemini_releases_for_tmdb_id", return_value=[]):
        assert dup.apply_phase4_checks([_item(tmdb_id=7, dup_non_verifie=True)])[0]["dup_non_verifie"] is True
        assert "dup_non_verifie" not in dup.apply_phase4_checks([_item(tmdb_id=7)])[0]


def test_ancien_doublon_tmdb_remis_a_envoyer_non_verifie(controle):
    """La recherche par nom ne l'a jamais vu."""
    ancien = _item(tmdb_id=8, status="duplicate", duplicate_source="tmdb_id", duplicate={})
    with patch.object(dup, "gemini_releases_for_tmdb_id", return_value=[]):
        item = dup.apply_phase4_checks([ancien])[0]
    assert (item["status"], item["dup_non_verifie"]) == ("pending", True)


@pytest.mark.parametrize("valeur, coupes", [("false", True), ("0", True), (" No ", True), (False, True),
                                            ("true", False), ("1", False), (None, False)])
def test_doublons_coupes_comme_la_cli(valeur, coupes):
    prefs = {} if valeur is None else {"DUPLICATE_ON": valeur}
    with patch.object(dup, "load_unit3dbot", return_value={"USER_PREFERENCES": prefs}):
        assert dup.doublons_coupes() is coupes


@pytest.mark.parametrize("route, cible", [
    ("/api/scan/tmdb", "enrich_items_with_tmdb"),
    ("/api/scan/recheck-tmdb-dup", "apply_phase4_checks"),
])
def test_routes_sans_texte_d_exception(analyses, route, cible):
    jobs, client = analyses
    with patch.object(jobs, cible, side_effect=RuntimeError("api_token=SECRET")), \
            patch.object(jobs.socketio, "emit"):
        reponse = client.post(route, json={"items": [_item()]})
    assert reponse.get_json() == {"error": "Erreur interne : RuntimeError"}


def test_recherche_tmdb_en_panne_leve_sans_la_cle(controle):
    requete = MagicMock()
    requete.get.side_effect = OSError("https://x/?api_token=SECRET")
    faux = {"requests": requete, "unit3dup.torrent": MagicMock()}
    with patch.dict(sys.modules, faux), pytest.raises(ConnectionError) as erreur:
        dup.gemini_releases_for_tmdb_id(7, "gemini")
    assert "SECRET" not in str(erreur.value)


@pytest.mark.parametrize("cause", ["tracker", "load"])
def test_aucun_controle_possible(controle, cause):
    panne = (patch.object(dup, "default_tracker_name", return_value=None) if cause == "tracker"
             else patch.object(dup, "charger_cli", side_effect=RuntimeError))
    with panne:
        assert dup.apply_duplicate_checks([_item()])[0][0]["dup_non_verifie"] is True
        coupes = {"USER_PREFERENCES": {"DUPLICATE_ON": "false"}}
        with patch.object(dup, "load_unit3dbot", return_value=coupes):
            assert "dup_non_verifie" not in dup.apply_duplicate_checks([_item()])[0][0]


def test_verification_coupee_sans_marque(controle):
    controle.user_preferences.DUPLICATE_ON = False
    assert "dup_non_verifie" not in dup.apply_duplicate_checks([_item(dup_non_verifie=True)])[0][0]


# ── Auto-upload ──────────────────────────────────────────────────────────────

@pytest.fixture()
def tableau(tmp_path):
    d = Dashboard(tmp_path / "d")
    yield d
    d.nettoyer()


_AUTO = """
from core import autoscan, duplicate
vus = []
def controle(items):
    vus.append(len(items))
    for i in items:
        if i["name"].startswith("Alpha"):
            i["status"] = "duplicate"
        elif i["name"].startswith("Bravo"):
            i["dup_non_verifie"] = True
    return items, LIMITE, []
duplicate.apply_duplicate_checks = controle
autoscan._LOT = 3
autoscan.envoi.vague_due = lambda secondes: True  # hors sujet ici
autoscan._STABLE_S = autoscan._REPOS_S = 0
autoscan._do_scan()
finir()
bilan["vus"] = vus
bilan["envoyes"] = sorted(j.item["name"].split(".")[0] for j in shared._jobs.values())
bilan["page"] = [i.get("dup_non_verifie") for e, d in evenements if e == "auto_scan_done" for i in d["items"]]
"""


@pytest.mark.parametrize("limite, envoyes, lots", [
    (False, ["Charlie", "Delta", "Echo"], [3, 3]),
    (True, ["Charlie"], [3]),
])
def test_auto_upload_controle_avant_d_envoyer(tableau, limite, envoyes, lots):
    d = tableau
    source = d.base / "source"
    source.mkdir()
    for repere in ("Alpha", "Bravo", "Charlie", "Delta", "Echo", "Foxtrot", "Golf"):
        (source / f"{banc.nom_release(repere)}.mkv").write_bytes(b"v" * 100)
    banc_envoi.activer(d, source, max_per_run=3)
    d.plan({"releases": [{"resultat": "en_seed", "etapes": ["envoi"]}], "code": 0})
    bilan = d.executer(f"LIMITE = {limite}\n" + _AUTO)
    assert bilan["envoyes"] == envoyes and bilan["vus"] == lots
    # Le balayage automatique ne cherche aucun doublon : la page le sait
    assert bilan["page"] == [True] * 7


_REPRISE = """
from core import autoscan, duplicate
vus, budget = [], [4]   # quatre contrôles par cycle, puis 429
def controle(items):
    limite = False
    for i in items:
        vus.append(i["name"].split(".")[0])
        if budget[0] <= 0:
            limite = True
            i["dup_non_verifie"] = True
        elif not i["name"].startswith("Golf"):
            i["status"] = "duplicate"
        budget[0] -= 1
    return items, limite, []
duplicate.apply_duplicate_checks = controle
autoscan._LOT = 3
autoscan.envoi.vague_due = lambda secondes: True  # hors sujet ici
autoscan._STABLE_S = autoscan._REPOS_S = 0
autoscan._do_scan()
budget[0] = 4
autoscan._do_scan()
finir()
bilan["vus"] = vus
bilan["envoyes"] = sorted(j.item["name"].split(".")[0] for j in shared._jobs.values())
"""


def test_auto_upload_reprend_apres_un_429(tableau):
    d = tableau
    source = d.base / "source"
    source.mkdir()
    reperes = ["Alpha", "Bravo", "Charlie", "Delta", "Echo", "Foxtrot", "Golf"]
    for repere in reperes:
        (source / f"{banc.nom_release(repere)}.mkv").write_bytes(b"v" * 100)
    banc_envoi.activer(d, source)
    d.plan({"releases": [{"resultat": "en_seed", "etapes": ["envoi"]}], "code": 0})
    bilan = d.executer(_REPRISE)
    # Cycle 1 : Echo et Foxtrot non contrôlés. Cycle 2 : il commence là, puis fait le tour
    assert bilan["vus"][:6] == reperes[:6] and bilan["vus"][6:9] == ["Echo", "Foxtrot", "Golf"]
    assert bilan["envoyes"] == ["Golf"]
