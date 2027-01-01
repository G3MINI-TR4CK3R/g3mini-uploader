"""Analyse affichée avant la fin : suivi par versions, limites 429, arrêt, serveur libre."""
import json
import subprocess
import sys
import threading
import time
from pathlib import Path
from unittest.mock import patch

import pytest

sys.path.insert(0, str(Path(__file__).parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from core import duplicate as dup  # noqa: E402
from core import fluide, suivi, tmdb_search  # noqa: E402
from core.saisons import regles  # noqa: E402
from test_gros_dossiers import _fonction, _js, analyses, controle  # noqa: E402,F401

WEB = Path(__file__).resolve().parents[1]


class Horloge:
    """Remplace ``time`` : une attente avance l'heure, rien ne dort."""

    def __init__(self):
        self.t, self.dodos, self.au_reveil = 1000.0, [], None

    def monotonic(self):
        return self.t

    def sleep(self, secondes):
        if secondes <= 0:
            return
        self.dodos.append(secondes)
        self.t += secondes
        if self.au_reveil:
            self.au_reveil()


@pytest.fixture()
def horloge(monkeypatch):
    h = Horloge()
    monkeypatch.setattr(suivi, "time", h)
    monkeypatch.setattr(fluide, "time", h)
    return h


def _items(n, **champs):
    return [{"id": str(i), "path": f"/m/F{i}", "name": f"F{i}", "type": "file",
             "status": "pending", "dup_non_verifie": True, **champs} for i in range(n)]


def _publie(n, **champs):
    s = suivi.Suivi()
    s.publier(_items(n, **champs))
    return s


def _non_verifies(s):
    return sum(bool(i.get("dup_non_verifie")) for i in s.lignes())


# ── Suivi par versions ───────────────────────────────────────────────────────

def test_seules_les_lignes_changees_ensuite():
    s = _publie(30)
    depart = s.etat(0)
    assert len(depart["items"]) == 30 and depart["n"] == 30
    copie = s.lignes()
    copie[3]["status"] = "duplicate"
    assert s.lignes()[3]["status"] == "pending"   # une copie, pas la ligne publiée
    s.publier(copie)
    suite = s.etat(depart["n"])
    assert [i["id"] for i in suite["items"]] == ["3"] and suite["n"] == 31
    assert s.etat(31)["items"] == []
    assert [i["id"] for i in s.lignes()] == [str(n) for n in range(30)]   # ordre gardé


def test_toutes_les_lignes_avant_la_fin(analyses, monkeypatch):
    jobs, client = analyses
    lache, evenements = threading.Event(), []

    def controler(items, *, rythme=None):
        lache.wait(10)
        for i in items:
            i.pop("dup_non_verifie", None)
        return items, False, []

    lignes = [{k: v for k, v in i.items() if k != "dup_non_verifie"} for i in _items(45)]
    monkeypatch.setattr(jobs.socketio, "emit", lambda nom, data=None: evenements.append(nom))
    monkeypatch.setattr(jobs, "load_web_config", lambda: {"source_folder": "/m"})
    monkeypatch.setattr(jobs, "sync_gemini_inventory", lambda *a, **k: (0, 0, True))
    monkeypatch.setattr(jobs, "scan_source", lambda *a, **k: (lignes, None, []))
    monkeypatch.setattr(jobs, "marquer_en_attente",
                        lambda items: [i.update(dup_non_verifie=True) for i in items])
    monkeypatch.setattr(jobs, "enrich_items_with_tmdb", lambda items, **k: items)
    monkeypatch.setattr(jobs, "apply_duplicate_checks", controler)

    tache = client.post("/api/scan", json={}).get_json()["task_id"]
    for _ in range(500):
        if "scan_lignes" in evenements:
            break
        time.sleep(0.01)
    premiere = client.get(f"/api/scan/status/{tache}?depuis=0").get_json()
    assert premiere["status"] == "running" and len(premiere["items"]) == 45
    assert all(i["dup_non_verifie"] for i in premiere["items"])
    assert (premiere["fait"], premiere["total"]) == (0, 45)
    assert client.get(f"/api/scan/status/{tache}").get_json() == {"status": "running"}

    lache.set()
    for _ in range(500):
        fin = client.get(f"/api/scan/status/{tache}?depuis={premiere['n']}").get_json()
        if fin["status"] != "running":
            break
        time.sleep(0.01)
    assert fin["status"] == "done" and len(fin["items"]) == 45 and "items" not in fin["result"]
    assert fin["result"]["unchecked_paths"] == [] and fin["result"]["arret"] == ""
    # Sans « depuis » : le résultat complet, comme avant
    complet = client.get(f"/api/scan/status/{tache}").get_json()
    assert len(complet["result"]["items"]) == 45


def test_inventaire_recoit_recursive(analyses, monkeypatch):
    jobs, client = analyses
    vus, fini = [], threading.Event()
    monkeypatch.setattr(jobs.socketio, "emit",
                        lambda nom, data=None: fini.set() if nom == "scan_done" else None)
    monkeypatch.setattr(jobs, "load_web_config", lambda: {"source_folder": "/m"})
    monkeypatch.setattr(jobs, "sync_gemini_inventory", lambda *a, **k: vus.append(k) or (0, 0, True))
    monkeypatch.setattr(jobs, "scan_source", lambda *a, **k: ([], None, []))
    client.post("/api/scan", json={"recursive": True})
    assert fini.wait(10) and vus == [{"force": False, "recursive": True}]


# ── Limite 429 ───────────────────────────────────────────────────────────────

@pytest.mark.parametrize("tmdb", [True, False])
def test_429_au_milieu_puis_tout_verifie(controle, horloge, tmdb):
    """90 requêtes par minute, 100 films : la tâche attend et reprend le même paquet."""
    fenetre, demandes = [0.0, 0], []

    def requete(genre, resultat):
        def faux(cle, *a, **k):
            if horloge.t - fenetre[0] >= 60:
                fenetre[:] = [horloge.t, 0]
            fenetre[1] += 1
            if fenetre[1] > 90:
                raise dup.RateLimitError("429", "60")
            demandes.append((genre, cle))
            return resultat
        return faux

    s = suivi.Suivi()
    s.publier([{**i, "tmdb_id": n + 1 if tmdb else 0} for n, i in enumerate(_items(100))])
    with patch.object(dup, "_duplicate_cache_ttl_sec", return_value=0), \
            patch.object(dup, "gemini_releases_for_tmdb_id", side_effect=requete("tmdb", [])), \
            patch.object(dup, "gemini_duplicate_check", side_effect=requete("nom", (False, None))):
        assert suivi.verifier(s, threading.Event(), dup.apply_duplicate_checks) == ""
    assert _non_verifies(s) == 0
    # Une recherche réussie n'est jamais refaite
    assert len(demandes) == len(set(demandes)) == (200 if tmdb else 100)
    assert sum(horloge.dodos) >= 60
    # Après le premier 429, les requêtes sont espacées
    assert any(0.69 < d < 0.71 for d in horloge.dodos)


def test_reprise_dans_visible_pendant_l_attente(horloge):
    s, vus, reponses = _publie(1), [], [True, False]

    def controler(items, *, rythme=None):
        limite = reponses.pop(0)
        if limite:
            rythme.limiter("45")
        else:
            items[0].pop("dup_non_verifie")
        return items, limite, []

    horloge.au_reveil = lambda: vus.append(s.etat(0)["reprise_dans"])
    assert suivi.verifier(s, threading.Event(), controler) == ""
    assert vus[0] == 44 and s.etat(0)["reprise_dans"] == 0 and _non_verifies(s) == 0


@pytest.mark.parametrize("valeur, attendu", [("30", 30), (None, 60), ("demain", 60), ("99999", 600)])
def test_retry_after(valeur, attendu):
    rythme = fluide.Rythme()
    rythme.limiter(valeur)
    assert rythme.prendre_attente() == attendu and rythme.espace == 0.7


def test_429_tmdb_attend_puis_recherche(horloge, monkeypatch):
    class Reponse:
        def __init__(self, code):
            self.status_code, self.headers = code, {"Retry-After": "20"}

        def raise_for_status(self):
            if self.status_code != 200:
                raise OSError(self.status_code)

        def json(self):
            return {"results": [{"id": 5, "title": "F0"}]}

    reponses = [Reponse(429), Reponse(200)]
    monkeypatch.setattr(tmdb_search, "_tmdb_auth", lambda: ({"a": "b"}, {}))
    monkeypatch.setattr(tmdb_search.requests, "get", lambda *a, **k: reponses.pop(0))
    s = _publie(1)

    def controler(items, *, rythme=None):
        assert items[0]["tmdb_id"] == 5
        return items, False, []

    assert suivi.verifier(
        s, threading.Event(), controler,
        lambda paquet, r: tmdb_search.enrich_items_with_tmdb(paquet, rythme=r)) == ""
    assert sum(horloge.dodos) >= 20 and not reponses


# ── Arrêt ────────────────────────────────────────────────────────────────────

def test_annulation_pendant_l_attente(horloge):
    s, annule = _publie(50), threading.Event()
    horloge.au_reveil = annule.set

    def controler(items, *, rythme=None):
        items[0].pop("dup_non_verifie")
        rythme.limiter()
        return items, True, []

    assert suivi.verifier(s, annule, controler) == "annule"
    # Vérifié : reste vérifié. Le reste ne l'est pas
    assert _non_verifies(s) == 49 and sum(horloge.dodos) <= 1


def test_annulation_entre_deux_paquets():
    s, annule, vus = _publie(50), threading.Event(), []

    def controler(items, *, rythme=None):
        vus.append([i["id"] for i in items])
        annule.set()
        return items, False, []

    assert suivi.verifier(s, annule, controler) == "annule"
    assert vus == [[str(n) for n in range(20)]]   # dans l'ordre du tableau


def test_annulation_garde_les_lignes(analyses, monkeypatch):
    jobs, client = analyses
    fini, entre, lache = threading.Event(), threading.Event(), threading.Event()

    def controler(items, *, rythme=None):
        entre.set()
        lache.wait(10)
        return items, False, []

    monkeypatch.setattr(jobs.socketio, "emit",
                        lambda nom, data=None: fini.set() if nom == "scan_done" else None)
    monkeypatch.setattr(jobs, "apply_duplicate_checks", controler)
    reponse = client.post("/api/scan/duplicates", json={"items": _items(30)}).get_json()
    tache = reponse["task_id"]
    assert reponse["n"] == 30 and entre.wait(10)
    assert client.post(f"/api/scan/{tache}/cancel").get_json() == {"ok": True}
    lache.set()
    assert fini.wait(10)
    etat = client.get(f"/api/scan/status/{tache}?depuis=0").get_json()
    assert etat["status"] == "cancelled" and len(etat["items"]) == 30


def test_erreurs_repetees_arretent_proprement(controle):
    s = _publie(200)
    with patch.object(dup, "gemini_duplicate_check", side_effect=ConnectionError("x")) as demande:
        assert suivi.verifier(s, threading.Event(), dup.apply_duplicate_checks) == "reseau"
    assert demande.call_count == 60 and _non_verifies(s) == 200 and s.fait == 60


def test_une_reussite_remet_le_compte_a_zero(controle):
    appels = []

    def parfois(path, tracker, **_):
        appels.append(path)
        if len(appels) % 20:
            raise ConnectionError("x")
        return False, None

    s = _publie(100)
    with patch.object(dup, "gemini_duplicate_check", side_effect=parfois):
        assert suivi.verifier(s, threading.Event(), dup.apply_duplicate_checks) == ""
    assert len(appels) == 100


def test_erreur_de_la_tache_sans_texte(analyses, monkeypatch):
    jobs, client = analyses
    fini = threading.Event()

    def panne(*a, **k):
        raise RuntimeError("api_token=SECRET")

    monkeypatch.setattr(jobs.socketio, "emit",
                        lambda nom, data=None: fini.set() if nom == "scan_done" else None)
    monkeypatch.setattr(jobs, "apply_duplicate_checks", panne)
    tache = client.post("/api/scan/duplicates", json={"items": _items(3)}).get_json()["task_id"]
    assert fini.wait(10)
    etat = client.get(f"/api/scan/status/{tache}?depuis=0").get_json()
    assert (etat["status"], etat["error"]) == ("error", "RuntimeError")
    assert "SECRET" not in json.dumps(etat) and len(etat["items"]) == 3


def test_verification_coupee(controle):
    """DUPLICATE_ON=false : aucune marque, aucune requête."""
    controle.user_preferences.DUPLICATE_ON = False
    items = [{k: v for k, v in i.items() if k != "dup_non_verifie"} for i in _items(30)]
    with patch.object(dup, "load_unit3dbot",
                      return_value={"USER_PREFERENCES": {"DUPLICATE_ON": "false"}}):
        dup.marquer_en_attente(items)
    s = suivi.Suivi()
    s.publier(items)
    assert _non_verifies(s) == 0
    with patch.object(dup, "gemini_duplicate_check", side_effect=AssertionError):
        assert suivi.verifier(s, threading.Event(), dup.apply_duplicate_checks) == ""
    assert _non_verifies(s) == 0 and s.fait == 30


# ── Serveur libre ────────────────────────────────────────────────────────────

def test_guessit_une_fois_par_nom(monkeypatch):
    import guessit
    vus, reel = [], guessit.guessit
    monkeypatch.setattr(guessit, "guessit", lambda nom: vus.append(nom) or reel(nom))
    fluide.deviner.cache_clear()
    from core.scanner import _parse_media_info
    nom = "Film.2020.1080p.WEB.H264-DEMO"
    _parse_media_info(nom)
    regles().lire_nom(nom, lecture=fluide.deviner)
    regles().codec_du_nom(nom, lecture=fluide.deviner)
    tmdb_search._parse_title_year(nom)
    assert vus == [nom]
    fluide.deviner.cache_clear()


_SERVEUR = """
import eventlet
eventlet.monkey_patch()
import sys
sys.path.insert(0, sys.argv[1])
import guessit
from core import scanner

# Battements du serveur vus par chaque lecture du disque, puis par chaque nom lu :
# un compte, et non une durée, pour ne pas dépendre de la charge de la machine
battements, disque, noms, fini = [], [], [], []

reel = scanner._item_size_gb
def lent(path, is_file):   # disque lent : bloque le fil qui le lit
    disque.append(len(battements))
    eventlet.patcher.original("time").sleep(0.02)
    return reel(path, is_file)
scanner._item_size_gb = lent
scanner.db_history_paths_set = lambda: set()

lire = guessit.guessit
def lire_nom(nom):
    noms.append(len(battements))
    return lire(nom)
guessit.guessit = lire_nom

def battement():
    while not fini:
        eventlet.sleep(0.001)
        battements.append(1)
fil = eventlet.spawn(battement)
eventlet.sleep(0.05)
items, erreur, _ = scanner.scan_source(sys.argv[2], [], {})
fini.append(1)
fil.wait()
print(len(items), len(set(disque)), len(set(noms)), items[0]["resolution"])
"""


def test_le_serveur_repond_pendant_un_scan(tmp_path):
    for n in range(60):   # 1,2 s de disque au total
        (tmp_path / f"Film{n}.2020.1080p.WEB-DEMO.mkv").write_bytes(b"x")
    r = subprocess.run([sys.executable, "-c", _SERVEUR, str(WEB), str(tmp_path)],
                       capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stderr[-2000:]
    nombre, disque, noms, resolution = r.stdout.split()
    assert (nombre, resolution) == ("60", "1080p"), r.stdout
    # Serveur figé : toutes les lectures verraient le même nombre de battements
    assert int(disque) > 10 and int(noms) > 30, r.stdout


# ── Page ─────────────────────────────────────────────────────────────────────

def test_page_met_a_jour_les_seules_lignes_changees():
    source = _js("dashboard-scan.js")
    maj = _fonction(source, "_majLignes")
    assert "renderPreview(" not in maj and "_redessinerLigne(" in maj
    assert "_retenir(c)" in maj and "_fusionner(item, neuve)" in maj
    ligne = _fonction(source, "_redessinerLigne")
    assert "_saisie(tr)" in ligne and "tr.replaceWith(" in ligne
    fusion = _fonction(source, "_fusionner")
    assert "tmdb_modifie" in fusion and "type_choisi" in fusion and "dup_non_verifie" in fusion
    assert "?depuis=${depuis}" in _fonction(source, "_waitForScanResult")
    assert "_reprendreAnalyse(src)" in _js("dashboard.js")
    accueil = (WEB / "templates" / "index.html").read_text(encoding="utf-8")
    assert 'id="btn-rescan"' in accueil


def test_page_ne_relance_pas_une_ligne_partie():
    jobs = _js("dashboard-jobs.js")
    creation = _fonction(jobs, "_doStartJobs")
    assert "_retirerLignes(" in creation and "jobs.toast.changed_meanwhile" in creation
    assert "toSend.map(i => ({ ...i }))" in _fonction(jobs, "startJobs")
    source = _js("dashboard-scan.js")
    assert "!_analyse.lancees.has(i.id)" in _fonction(source, "_premieresLignes")


@pytest.mark.parametrize("langue", ["fr", "en", "es", "it", "de"])
def test_textes(langue):
    textes = json.loads((WEB / "static" / "locales" / f"{langue}.json").read_text(encoding="utf-8"))
    for cle in ("jobs.badge.to_check", "jobs.toast.changed_meanwhile", "scan.progress.verification",
                "scan.progress.reprise", "scan.progress.reprise_tmdb", "scan.btn.stop",
                "scan.toast.stopped", "scan.echec.reseau"):
        assert textes.get(cle), cle


def test_cle_de_memoire_lue_hors_de_la_boucle(tmp_path, monkeypatch):
    """_identite parcourt le dossier : jamais dans la boucle eventlet."""
    vus = []
    monkeypatch.setattr(dup, "disque", lambda f, *a: vus.append(f) or f(*a))
    dup._dup_cache_key(str(tmp_path), "gemini")
    assert dup._identite in vus


def test_episode_absolu_converti_une_seule_fois(monkeypatch):
    """Après un 429 TMDB, le même paquet est enrichi à nouveau."""
    monkeypatch.setattr(tmdb_search, "_tmdb_auth", lambda: ({"a": "b"}, {}))
    monkeypatch.setattr(tmdb_search, "_find_season_for_abs_ep", lambda i, ep, h, p: (2, ep - 12))
    items = _items(1, tmdb_id=5, absolute_episode=True, episode_num=30)
    items.append({**_items(2)[1]})   # sans ID : le second appel a quelque chose à chercher
    monkeypatch.setattr(tmdb_search, "search_tmdb_item", lambda *a, **k: None)
    for _ in range(2):
        tmdb_search.enrich_items_with_tmdb(items)
    assert (items[0]["season_num"], items[0]["episode_num"]) == (2, 18)


# ── Après relecture ──────────────────────────────────────────────────────────

def _toujours_limite(annonce="1"):
    def controler(items, *, rythme=None):
        rythme.limiter(annonce)
        return items, True, []
    return controler


def test_429_sans_fin_renonce(horloge):
    s, attentes = _publie(30), []
    reel = s.patienter
    s.patienter = lambda secondes, *a: attentes.append(secondes) or reel(secondes, *a)
    assert suivi.verifier(s, threading.Event(), _toujours_limite()) == "reseau"
    assert attentes == [1, 10, 30, 60, 120] and _non_verifies(s) == 30


def test_une_reussite_remet_les_attentes_a_zero():
    rythme = fluide.Rythme()
    for _ in range(12):
        rythme.reussites += 1
        rythme.limiter("2")
        assert rythme.prendre_attente() == 2


def test_tmdb_limite_sans_fin_on_continue_sans_lui(horloge):
    s, essais = _publie(45), []

    def enrichir(paquet, rythme):
        essais.append(len(paquet))
        rythme.limiter("1")
        return paquet

    def controler(items, *, rythme=None):
        for i in items:
            i.pop("dup_non_verifie")
        return items, False, []

    assert suivi.verifier(s, threading.Event(), controler, enrichir) == ""
    assert essais == [20] * 6 and _non_verifies(s) == 0


def test_arreter_dans_un_paquet(controle):
    """Plus aucune requête après « Arrêter » ; le reste du paquet reste non vérifié."""
    s, annule, demandes = _publie(20), threading.Event(), []

    def demander(path, tracker, **_):
        demandes.append(path)
        annule.set()
        return False, None

    with patch.object(dup, "gemini_duplicate_check", side_effect=demander):
        assert suivi.verifier(s, annule, dup.apply_duplicate_checks) == "annule"
    assert len(demandes) <= 3 and _non_verifies(s) >= 17   # 3 fils au plus étaient partis


def test_arreter_pendant_l_espacement(horloge):
    annule = threading.Event()
    rythme = fluide.Rythme(annule)
    rythme.limiter()
    assert rythme.passer() is True
    horloge.au_reveil = annule.set
    assert rythme.passer() is False and rythme.passer() is False


def test_429_tmdb_arrete_la_recherche_par_nom(controle):
    with patch.object(dup, "gemini_releases_for_tmdb_id", side_effect=dup.RateLimitError("429")), \
            patch.object(dup, "gemini_duplicate_check") as demande:
        items, limite, _ = dup.apply_duplicate_checks(_items(3, tmdb_id=7), rythme=fluide.Rythme())
    assert limite and not demande.called and all(i["dup_non_verifie"] for i in items)


def test_cle_calculee_une_fois_par_ligne(controle, monkeypatch):
    vus = []
    monkeypatch.setattr(dup, "_identite", lambda p: vus.append(p) or "x")
    with patch.object(dup, "gemini_duplicate_check", return_value=(False, None)):
        dup.apply_duplicate_checks(_items(3))
    assert len(vus) == 3


def test_cache_coupe_sans_cle(monkeypatch):
    monkeypatch.setattr(dup, "_duplicate_cache_ttl_sec", lambda: 0)
    monkeypatch.setattr(dup, "_dup_cache_key", lambda *a: pytest.fail("clé calculée"))
    assert dup.lookup_duplicate_cache("/m/F", "gemini", 0.0) is None


def test_taille_et_chemin_lus_hors_de_la_boucle():
    source = (WEB / "core" / "duplicate.py").read_text(encoding="utf-8")
    assert "disque(System.get_size, media.torrent_path)" in source
    assert "cli=cli, taille=taille)" in source and "disque(_resoudre, path_str)" in source


def test_doublons_ne_cherche_pas_un_id_vide_a_la_main(analyses, monkeypatch):
    jobs, client = analyses
    fini, vus = threading.Event(), []
    monkeypatch.setattr(jobs.socketio, "emit",
                        lambda nom, data=None: fini.set() if nom == "scan_done" else None)
    monkeypatch.setattr(jobs, "enrich_items_with_tmdb",
                        lambda items, **k: vus.extend(i["id"] for i in items))
    monkeypatch.setattr(jobs, "apply_duplicate_checks", lambda items, **k: (items, False, []))
    items = _items(3)
    items[1].update(tmdb_modifie=True, tmdb_id=0)
    client.post("/api/scan/duplicates", json={"items": items})
    assert fini.wait(10) and vus == ["0", "2"]


def test_page_selection_de_masse_notee():
    source = _js("dashboard-scan.js")
    masse = _fonction(source, "_selectionner")
    assert "visibleScanItems()" in masse and "_choix.set(" in masse
    for nom in ("_selectByStatus", "_selectByType", "_invertSelection"):
        assert "_selectionner(" in _fonction(source, nom), nom


def test_page_saisies_gardees_avec_la_tache():
    source = _js("dashboard-scan.js")
    memoire = _fonction(source, "_memoriserSuivi")
    assert "decoches, saisies }" in memoire and "i.tmdb_modifie || i.type_choisi" in memoire
    assert "_analyse.decoches" in _fonction(source, "_premieresLignes")
    assert "?.taskId === _analyse.taskId" in _fonction(source, "_finSuivi")
    assert "data.task_id}/cancel" in _fonction(source, "recheckDuplicates")


def test_page_copie_du_serveur():
    page = _js("dashboard.js")
    assert page.count("await getScanCacheWithFallback(") == 2
    assert "clearScanCache(folder)" in _fonction(page, "setScanCache")
    assert "setTimeout(() => setScanCacheWithServer(folder, items)" in _fonction(page, "setScanCache")
    for nom in ("ignoreSelectedReleases", "ignoreAllDuplicates"):
        assert "setScanCacheWithServer(" in _fonction(_js("dashboard-scan.js"), nom), nom
    source = _js("dashboard-scan.js")
    for nom in ("_retirerLignes", "_bilanDoublons"):
        assert "setScanCacheWithServer(" in _fonction(source, nom), nom


def test_page_collection_forcee_retiree():
    creation = _fonction(_js("dashboard-jobs.js"), "_doStartJobs")
    assert "refusees = (second.a_confirmer || [])" in creation
    assert "new Set(refusees)" in creation


def test_tri_sur_toute_la_liste():
    source = _js("dashboard-scan.js")
    assert "_trier(visibleScanItems())" in _fonction(source, "renderPreview")
    assert "sort(" not in _fonction(source, "_buildRows")
