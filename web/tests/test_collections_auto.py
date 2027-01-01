# -*- coding: utf-8 -*-
"""Envoi automatique des collections : tous les numéros TMDB sûrs, ou rien. TMDB est simulé."""
import json
import sys
from pathlib import Path

import pytest

ICI = Path(__file__).resolve()
sys.path.insert(0, str(ICI.parent))
sys.path.insert(0, str(ICI.parents[1]))
sys.path.insert(0, str(ICI.parents[2]))

pytest.importorskip("pydantic")

from core import duplicate, tmdb_search  # noqa: E402
import banc_envoi  # noqa: E402
from test_collections_tmdb import FauxTMDB, _Reponse  # noqa: E402

_VRAI_CONTROLE = duplicate.apply_duplicate_checks

_Q = "1080p.WEB.H264-GRP"


class Banc:
    """``_do_scan`` en vrai sur un dossier : historique, file, tracker et jobs simulés.

    L'envoi automatique est activé, avec accord ; il suit ``self.equipes``.
    """

    def __init__(self, tmp_path, monkeypatch):
        from core import autoscan, conf, db, duplicate, envoi, job, scanner, torrent
        monkeypatch.setattr(torrent, "noms_incomplets", set)
        # Saisons complètes selon TMDB : voir test_saisons_completes
        monkeypatch.setattr(tmdb_search, "saison_retenue", lambda pack, limite, **_: None)
        monkeypatch.setattr(autoscan, "_complets", {})
        from extensions import socketio
        self.autoscan, self.source = autoscan, tmp_path / "source"
        self.source.mkdir()
        self.tmdb = FauxTMDB(monkeypatch)
        self.jobs, self.evenements, self.controles = [], [], []
        self.historique, self.en_file, self.doublons = set(), {}, set()
        self.limite = False
        self.reglages = banc_envoi.reglages(self.source)
        self.equipes, self.etats = {"GRP"}, {}
        monkeypatch.setattr(autoscan, "load_web_config", lambda: self.reglages)
        monkeypatch.setattr(envoi, "reglages",
                            lambda: conf._deep_merge(conf._web_defaults(), self.reglages))
        monkeypatch.setattr(envoi, "equipes_suivies", lambda: set(self.equipes))
        monkeypatch.setattr(envoi, "_publie", None)
        monkeypatch.setattr(db, "db_state_get", lambda cle: dict(self.etats.get(cle, {})))
        monkeypatch.setattr(db, "db_state_set", lambda cle, etat: self.etats.update({cle: etat}))
        monkeypatch.setattr(autoscan, "tags_d_analyse", lambda: [])
        monkeypatch.setattr(autoscan, "_reprise", None)
        # L'attente de fichiers stables a ses propres tests
        for nom, valeur in (("_STABLE_S", 0), ("_REPOS_S", 0), ("_suivi", None), ("_juges", {}),
                            ("_pause", 0.0), ("_montre", None), ("_suspension", None)):
            monkeypatch.setattr(autoscan, nom, valeur)
        monkeypatch.setattr(autoscan, "_numeros", {}, raising=False)
        monkeypatch.setattr(autoscan, "_attentes", {}, raising=False)
        monkeypatch.setattr(scanner, "db_history_paths_set", lambda: set(self.historique))
        monkeypatch.setattr(db, "db_history_outcome_paths", lambda: set(self.historique))
        monkeypatch.setattr(db, "db_history_reprises", lambda: set())
        self.ignorees = {}      # faute de numéro TMDB : chemin -> date
        monkeypatch.setattr(db, "db_history_sans_numero", lambda: dict(self.ignorees))
        monkeypatch.setattr(conf, "load_queue_state", lambda: self.en_file)
        monkeypatch.setattr(conf, "charger_cli", lambda: None)
        monkeypatch.setattr(duplicate, "apply_duplicate_checks", self.controler)
        monkeypatch.setattr(job, "ajouter_job", lambda j, **_: self.jobs.append(j.item))
        monkeypatch.setattr(socketio, "emit", lambda e, d=None, **_: self.evenements.append((e, d)))

    def controler(self, items):
        self.controles.append([dict(i) for i in items])
        for i in items:
            if self.limite:
                i["dup_non_verifie"] = True
            elif i["name"] in self.doublons:
                i["status"] = "duplicate"
        return items, self.limite, []

    def collection(self, dossier, *noms) -> list:
        chemins = []
        for nom in noms:
            chemin = self.source / dossier / f"{nom}.mkv"
            chemin.parent.mkdir(exist_ok=True)
            chemin.write_bytes(b"x" * 1024)
            chemins.append(str(chemin))
        return chemins

    def cycle(self, *, vague=True):
        """Un passage de l'auto-scan ; ``vague`` : l'intervalle est écoulé."""
        if vague:
            self.etats.setdefault("envoi_auto", {})["repere"] = 0
        self.jobs.clear()
        self.autoscan._do_scan()
        return sorted(Path(j["path"]).stem.split(f".{_Q}")[0] for j in self.jobs)

    def attentes(self) -> dict:
        return {Path(c).name: ([Path(f).stem.split(f".{_Q}")[0] for f in a["films"]], a["panne"])
                for c, a in self.autoscan.get_status()["collections"].items()}


@pytest.fixture()
def banc(tmp_path, monkeypatch):
    b = Banc(tmp_path, monkeypatch)
    for n, (titre, annee) in enumerate((("Heat", 1995), ("Ronin", 1998), ("Alien", 1979),
                                        ("Brazil", 1985), ("Amélie", 2001)), 1):
        b.tmdb.ajouter(n, titre, annee, pays="FR" if titre == "Amélie" else "US")
    return b


def test_tout_sur_chaque_film_part_avec_son_numero(banc):
    films = banc.collection("Saga.Pack", f"Amélie.2001.{_Q}", f"Heat.1995.{_Q}")
    assert banc.cycle() == ["Amélie.2001", "Heat.1995"]
    assert [(j["path"], j["type"], j["tmdb_id"], j["tmdb_genre"], j["tmdb_origin"], j["tmdb_year"],
             j["tmdb_title"], j["files"]) for j in banc.jobs] == [
        (films[0], "file", 5, "movie", "FR", None, "", []),
        (films[1], "file", 1, "movie", "US", None, "", [])]
    # Posés avant le contrôle des doublons
    assert [(u["tmdb_id"], u["resolution"]) for u in banc.controles[0]] == [(5, "1080p"), (1, "1080p")]
    assert banc.attentes() == {}


def test_un_seul_pas_sur_rien_ne_part_et_la_raison_est_visible(banc, caplog):
    banc.collection("Saga.Pack", f"Heat.1995.{_Q}", f"Inconnu.2003.{_Q}")
    banc.collection("Autre.Pack", f"Alien.1979.{_Q}", f"Brazil.1985.{_Q}")
    with caplog.at_level("WARNING", logger="core.autoscan"):
        assert banc.cycle() == ["Alien.1979", "Brazil.1985"]
    assert banc.attentes() == {"Saga.Pack": (["Inconnu.2003"], False)}
    ligne, = [r.getMessage() for r in caplog.records if "Saga.Pack" in r.getMessage()]
    assert "à confirmer pour 1 film(s) : Inconnu.2003" in ligne
    # La page est prévenue, et le retrouve après un rechargement
    assert banc.evenements[-1][0] in ("auto_scan_collections", "auto_scan_envoi", "job_list")
    envoye = [d for e, d in banc.evenements if e == "auto_scan_collections"][-1]
    assert envoye == banc.autoscan.get_status()["collections"]
    page = [i for e, d in banc.evenements if e == "auto_scan_done" for i in d["items"]]
    assert {i["status"] for i in page} == {"pending"}


@pytest.mark.parametrize("code", [429, 500])
def test_panne_et_429_tmdb_rien_ne_part_et_on_reessaie(banc, code):
    banc.collection("Saga.Pack", f"Heat.1995.{_Q}", f"Ronin.1998.{_Q}")
    banc.tmdb.code = code
    assert banc.cycle() == []
    assert banc.attentes() == {"Saga.Pack": (["Heat.1995", "Ronin.1998"], True)}
    banc.tmdb.code = None
    assert banc.cycle() == ["Heat.1995", "Ronin.1998"]
    assert banc.attentes() == {}


def test_apres_un_429_tmdb_les_collections_suivantes_ne_demandent_rien(banc):
    for n in range(4):
        banc.collection(f"Saga{n}.Pack", *(f"Film{n}{m}.2001.{_Q}" for m in range(6)))
    banc.tmdb.code = 429
    assert banc.cycle() == []
    assert len(banc.tmdb.appels) <= 4


def test_pas_sure_memorisee_jusqu_au_changement_des_fichiers(banc):
    banc.collection("Saga.Pack", f"Heat.1995.{_Q}", f"Inconnu.2003.{_Q}")
    assert banc.cycle() == [] and banc.tmdb.appels
    banc.tmdb.appels.clear()
    banc.tmdb.ajouter(9, "Inconnu", 2003)
    assert banc.cycle() == [] and banc.tmdb.appels == []
    assert banc.attentes() == {"Saga.Pack": (["Inconnu.2003"], False)}
    Path(banc.source / "Saga.Pack" / f"Inconnu.2003.{_Q}.mkv").write_bytes(b"y" * 2048)
    assert banc.cycle() == ["Heat.1995", "Inconnu.2003"] and banc.tmdb.appels
    assert banc.attentes() == {}


@pytest.mark.parametrize("fiche_serie", [True, False])
def test_episode_au_milieu(banc, fiche_serie):
    if fiche_serie:
        banc.tmdb.ajouter(7, "Serie", 2001, genre="tv")
    banc.collection("Saga.Pack", f"Heat.1995.{_Q}", f"Serie.2001.S01E02.{_Q}", f"Ronin.1998.{_Q}")
    envoyes = banc.cycle()
    if fiche_serie:
        assert [(j["tmdb_id"], j["tmdb_genre"], j["episode_num"]) for j in banc.jobs] == [
            (1, "movie", None), (2, "movie", None), (7, "tv", 2)]
    else:
        assert envoyes == [] and banc.attentes() == {"Saga.Pack": (["Serie.2001.S01E02"], False)}


def test_making_of(banc):
    banc.collection("Saga.Pack", f"Heat.1995.{_Q}", f"Heat.1995.Making.Of.{_Q}", f"Ronin.1998.{_Q}")
    assert banc.cycle() == []
    assert banc.attentes() == {"Saga.Pack": (["Heat.1995", "Heat.1995.Making.Of"], False)}


def test_films_deja_partis(banc):
    films = banc.collection("Saga.Pack", f"Heat.1995.{_Q}", f"Ronin.1998.{_Q}", f"Alien.1979.{_Q}")
    banc.historique = {films[0]}
    assert banc.cycle() == ["Alien.1979", "Ronin.1998"]


@pytest.mark.parametrize("ou", ["historique", "en_file"])
def test_jumeau_deja_parti_ou_en_file(banc, ou):
    films = banc.collection("Saga.Pack", f"Heat.1995.{_Q}", "Heat.1995.720p.WEB.H264-GRP",
                            f"Ronin.1998.{_Q}")
    if ou == "historique":
        banc.historique = {films[0]}
    else:
        banc.en_file = {"j": {"path": films[0]}}
    assert banc.cycle() == []


def test_doublon_sur_un_film_les_autres_partent(banc):
    banc.collection("Saga.Pack", f"Heat.1995.{_Q}", f"Ronin.1998.{_Q}")
    banc.doublons = {f"Heat.1995.{_Q}.mkv"}
    assert banc.cycle() == ["Ronin.1998"]
    assert banc.attentes() == {}


def test_429_du_tracker_puis_reprise_sans_nouvelle_recherche(banc):
    banc.collection("Saga.Pack", f"Heat.1995.{_Q}", f"Ronin.1998.{_Q}")
    banc.limite = True
    assert banc.cycle() == []
    assert banc.autoscan._reprise == str(banc.source / "Saga.Pack")
    banc.limite = False
    banc.tmdb.appels.clear()
    assert banc.cycle() == ["Heat.1995", "Ronin.1998"]
    assert banc.tmdb.appels == []


def test_quota_une_collection_compte_pour_un_la_pas_sure_pour_rien(banc):
    banc.collection("A.Pack", f"Heat.1995.{_Q}", f"Inconnu.2003.{_Q}")
    banc.collection("B.Pack", f"Ronin.1998.{_Q}", f"Alien.1979.{_Q}")
    banc.collection("C.Pack", f"Brazil.1985.{_Q}", f"Amélie.2001.{_Q}")
    banc.reglages["auto_upload"]["max_per_run"] = 1
    assert banc.cycle() == ["Alien.1979", "Ronin.1998"]


def test_auto_upload_coupe_plus_de_raison_a_montrer(banc):
    banc.collection("Saga.Pack", f"Heat.1995.{_Q}", f"Inconnu.2003.{_Q}")
    banc.cycle()
    banc.reglages["auto_upload"]["enabled"] = False
    banc.cycle()
    assert banc.attentes() == {}
    assert [d for e, d in banc.evenements if e == "auto_scan_collections"][-1] == {}


def test_la_page_montre_la_raison_dans_les_5_langues():
    static = ICI.parents[1] / "static"
    scan = (static / "js" / "dashboard-scan.js").read_text(encoding="utf-8")
    base = (static / "js" / "dashboard.js").read_text(encoding="utf-8")
    assert "${_collectionRetenueHtml(item)}" in scan
    assert 'socket.on("auto_scan_collections"' in base and "/api/autoscan/status" in base
    for langue in ("fr", "en", "es", "it", "de"):
        textes = json.loads((static / "locales" / f"{langue}.json").read_text("utf-8"))
        assert "{0}" in textes["jobs.collection.a_confirmer"]
        assert textes["jobs.collection.tmdb_panne"]


# ── La collection entière, sous le nom de son dossier (vrai contrôle des doublons) ──

_GO = 1024 ** 3


class Tracker:
    """``requests.get`` du tracker : les releases, et une panne sur la recherche d'un dossier."""

    def __init__(self, banc, monkeypatch):
        self.banc, self.releases, self.noms, self.panne = banc, [], [], None
        monkeypatch.setattr(tmdb_search.requests, "get", self.get)

    def ajouter(self, nom, go, tmdb_id=0):
        self.releases.append({"id": len(self.releases) + 1,
                              "attributes": {"name": nom, "size": int(go * _GO), "tmdb_id": tmdb_id}})

    def get(self, url, params=None, **options):
        if "themoviedb" in url:
            return self.banc.tmdb.get(url, params, **options)
        mots = params.get("name")
        if mots is None:
            trouves = [r for r in self.releases
                       if str(r["attributes"]["tmdb_id"]) == str(params.get("tmdbId"))]
        else:
            self.noms.append(mots)
            if self.panne and "saga" in mots.lower():
                return _Reponse(self.panne, {})
            cherches = set(mots.lower().split())
            trouves = [r for r in self.releases
                       if cherches <= set(r["attributes"]["name"].lower().split("."))]
        return _Reponse(200, {"data": trouves})


@pytest.fixture()
def tracker(banc, tmp_path, monkeypatch):
    from core import db, duplicate, gemini_inventory
    monkeypatch.setattr(duplicate, "apply_duplicate_checks", _VRAI_CONTROLE)
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "t.db")
    monkeypatch.setattr(db, "_db_existed", False)
    db.init_db()
    duplicate.charger_cli()
    from common.settings import Load
    Load()
    from unit3dup import config_settings
    monkeypatch.setattr(config_settings.user_preferences, "SIZE_TH", 10)
    monkeypatch.setattr(config_settings.user_preferences, "DUPLICATE_ON", True)
    monkeypatch.setattr(duplicate, "_duplicate_skip_threshold_pct", lambda: 0.0)
    monkeypatch.setattr(duplicate, "default_tracker_name", lambda: "gemini")
    monkeypatch.setattr(gemini_inventory, "get_inventory_list", lambda: [])
    duplicate.vider_memoire()
    yield Tracker(banc, monkeypatch)
    duplicate.vider_memoire()


def _saga(banc) -> list:
    """Deux films de 8 et 4 Go (fichiers creux)."""
    films = banc.collection("Saga.Pack", f"Heat.1995.{_Q}", f"Ronin.1998.{_Q}")
    for chemin, go in zip(films, (8, 4)):
        with open(chemin, "r+b") as f:
            f.truncate(go * _GO)
    return films


@pytest.mark.parametrize("nom, go, statut", [
    ("Saga.Pack", 12, "duplicate"),                 # certaine
    (f"Saga.Pack.{_Q}", 12.5, "duplicate_ask"),     # possible
])
def test_collection_entiere_en_ligne_rien_ne_part(banc, tracker, monkeypatch, nom, go, statut):
    _saga(banc)
    tracker.ajouter(nom, go)
    lignes = []

    def controle(items):
        rendu = _VRAI_CONTROLE(items)
        lignes.extend((i["type"], i["status"]) for i in rendu[0])
        return rendu

    monkeypatch.setattr(duplicate, "apply_duplicate_checks", controle)
    assert banc.cycle() == []
    assert ("collection", statut) in lignes


@pytest.mark.parametrize("nom, go", [("Saga.Pack", 12), (f"Saga.Pack.{_Q}", 12.5)])
def test_collection_entiere_en_ligne_apres_un_film_parti(banc, tracker, nom, go):
    banc.historique = {_saga(banc)[0]}
    tracker.ajouter(nom, go)
    assert banc.cycle() == []


def test_un_film_sur_deux_en_ligne_l_autre_part(banc, tracker):
    _saga(banc)
    tracker.ajouter(f"Heat.1995.{_Q}", 8, tmdb_id=1)
    assert banc.cycle() == ["Ronin.1998"]


def test_collection_possible_non_masquee_par_un_film_en_ligne(banc, tracker):
    _saga(banc)
    tracker.ajouter(f"Heat.1995.{_Q}", 8, tmdb_id=1)
    tracker.ajouter(f"Saga.Pack.{_Q}", 12.5)
    assert banc.cycle() == []


def test_le_dossier_n_ajoute_qu_une_recherche(banc, tracker):
    _saga(banc)
    assert banc.cycle() == ["Heat.1995", "Ronin.1998"]
    assert sorted(tracker.noms) == sorted(set(tracker.noms))
    assert [m for m in tracker.noms if "saga" in m.lower()] and len(tracker.noms) == 3


@pytest.mark.parametrize("panne", [429, 500])
@pytest.mark.parametrize("film_en_ligne", [False, True])
def test_dossier_sans_reponse_rien_ne_part_puis_reprise(banc, tracker, panne, film_en_ligne):
    _saga(banc)
    if film_en_ligne:
        tracker.ajouter(f"Heat.1995.{_Q}", 8, tmdb_id=1)
    tracker.panne = panne
    assert banc.cycle() == []
    assert banc.autoscan._reprise == (str(banc.source / "Saga.Pack") if panne == 429 else None)
    tracker.panne = None
    tracker.noms.clear()
    assert banc.cycle() == (["Ronin.1998"] if film_en_ligne else ["Heat.1995", "Ronin.1998"])
    assert all("saga" in m.lower() for m in tracker.noms)      # les films ne sont pas redemandés


def test_collection_en_ligne_ne_prend_pas_de_quota(banc, tracker):
    _saga(banc)
    banc.collection("Ailleurs.Pack", f"Alien.1979.{_Q}", f"Brazil.1985.{_Q}")
    tracker.ajouter("Saga.Pack", 12)
    banc.reglages["auto_upload"]["max_per_run"] = 1
    banc.autoscan._reprise = str(banc.source / "Saga.Pack")     # elle passe la première
    assert banc.cycle() == ["Alien.1979", "Brazil.1985"]
    assert [m for m in tracker.noms if "saga" in m.lower()]
