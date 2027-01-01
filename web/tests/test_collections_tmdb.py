# -*- coding: utf-8 -*-
"""Collections : un numéro TMDB par film, jamais deviné. TMDB est toujours simulé."""
import argparse
import json
import re
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

ICI = Path(__file__).resolve()
sys.path.insert(0, str(ICI.parent))
sys.path.insert(0, str(ICI.parents[1]))
sys.path.insert(0, str(ICI.parents[2]))

from banc_dashboard import Dashboard  # noqa: E402
from core import tmdb_search  # noqa: E402

_Q = "1080p.WEB.H264-GRP"


class FauxTMDB:
    """``/search/{movie,tv}`` et ``/{movie,tv}/N`` sur un petit catalogue."""

    def __init__(self, monkeypatch):
        self.fiches, self.appels, self.code, self.pages = {}, [], None, 1
        monkeypatch.setattr(tmdb_search, "_tmdb_auth", lambda: ({"Authorization": "x"}, {}))
        monkeypatch.setattr(tmdb_search.requests, "get", self.get)
        monkeypatch.setattr(tmdb_search, "_en_title_cache", {})

    def ajouter(self, numero, titre, annee, *, en=None, origine=None, pays="US", genre="movie", genres=()):
        self.fiches[genre, numero] = {
            "id": numero, "fr": titre, "en": en or titre, "origine": origine or en or titre,
            "date": f"{annee}-05-01", "pays": pays, "genres": list(genres)}
        return numero

    def get(self, url, params=None, **_):
        chemin = url.split("/3/", 1)[1]
        self.appels.append((chemin, dict(params or {})))
        if self.code:
            return _Reponse(self.code, {})
        langue = "en" if params.get("language") == "en-US" else "fr"
        genre = chemin.split("/")[1] if chemin.startswith("search/") else chemin.split("/")[0]
        nom, nom_origine, date = (("title", "original_title", "release_date") if genre == "movie"
                                  else ("name", "original_name", "first_air_date"))

        def rendu(f):
            return {"id": f["id"], nom: f[langue], nom_origine: f["origine"], date: f["date"]}

        if chemin.startswith("search/"):
            annee = params.get("primary_release_year") or params.get("first_air_date_year")
            mots = _mots(params["query"])
            return _Reponse(200, {"total_pages": self.pages if annee else 1, "results": [
                rendu(f) for (g, _n), f in self.fiches.items()
                if g == genre and (not annee or f["date"].startswith(str(annee)))
                and any(mots <= _mots(f[c]) for c in ("fr", "en", "origine"))]})
        fiche = self.fiches.get((genre, int(chemin.split("/")[1])))
        if not fiche:
            return _Reponse(404, {})
        return _Reponse(200, {**rendu(fiche), "production_countries": [{"iso_3166_1": fiche["pays"]}],
                              "genres": [{"id": g} for g in fiche["genres"]]})


class _Reponse:
    def __init__(self, code, corps):
        self.status_code, self.corps, self.headers = code, corps, {}

    def raise_for_status(self):
        if self.status_code >= 400:
            raise OSError(self.status_code)

    def json(self):
        return self.corps


def _mots(texte):
    return set(re.findall(r"\w+", texte.lower()))


@pytest.fixture()
def tmdb(monkeypatch):
    return FauxTMDB(monkeypatch)


def _chercher(nom, genre="movie"):
    import threading
    return tmdb_search.numero_du_film(nom, genre, threading.Event())


def _resume(film):
    return film["etat"], film.get("id")


# ── La recherche ─────────────────────────────────────────────────────────────

def test_trilogie_chaque_film_a_son_numero(tmdb):
    for n, (titre, annee) in enumerate((("Matrix", 1999), ("Matrix Reloaded", 2003),
                                        ("Matrix Revolutions", 2003)), 1):
        tmdb.ajouter(n, titre, annee)
    noms = ("Matrix.1999", "Matrix.Reloaded.2003", "Matrix.Revolutions.2003")
    assert [_resume(_chercher(f"{n}.{_Q}.mkv")) for n in noms] == [("sur", 1), ("sur", 2), ("sur", 3)]


@pytest.mark.parametrize("nom, attendu", [
    ("Dune.2021", ("sur", 2)), ("Dune.1984", ("sur", 1)),       # remake : l'année tranche
    ("Dune", ("a_confirmer", 1)),                               # sans année
    ("Dune.2030", ("a_confirmer", 2)),                   # année la plus proche
])
def test_remake_et_sans_annee(tmdb, nom, attendu):
    tmdb.ajouter(1, "Dune", 1984)
    tmdb.ajouter(2, "Dune", 2021)
    assert _resume(_chercher(f"{nom}.{_Q}.mkv")) == attendu


@pytest.mark.parametrize("autre, annee", [
    ("Pinocchio", 2022),                            # homonymes la même année
    ("Guillermo del Toro's Pinocchio", 2022),       # tous les mots du titre, même année
    ("Pinocchio", 2021), ("Pinocchio", 2023),       # même titre à un an près
])
def test_une_rivale_interdit_la_certitude(tmdb, autre, annee):
    tmdb.ajouter(1, "Pinocchio", 2022)
    tmdb.ajouter(2, autre, annee)
    assert _chercher(f"Pinocchio.2022.{_Q}.mkv")["etat"] == "a_confirmer"


def test_annee_decalee_d_un_an(tmdb):
    tmdb.ajouter(1, "Heat", 1995)
    assert _resume(_chercher(f"Heat.1996.{_Q}.mkv")) == ("a_confirmer", 1)


@pytest.mark.parametrize("nom", [
    "Le.Voyage.de.Chihiro.2001",        # titre français
    "Spirited.Away.2001",               # titre anglais
    "千と千尋の神隠し.2001",            # titre d'origine
])
def test_titre_traduit_anglais_ou_japonais(tmdb, nom):
    tmdb.ajouter(129, "Le Voyage de Chihiro", 2001, en="Spirited Away", origine="千と千尋の神隠し")
    assert _resume(_chercher(f"{nom}.{_Q}.mkv")) == ("sur", 129)


def test_numero_d_ordre_en_tete_toujours_a_confirmer(tmdb):
    tmdb.ajouter(1, "Rocky", 1976)
    for nom in ("01 - Rocky (1976)", "1. Rocky 1976"):
        assert _resume(_chercher(f"{nom} {_Q}.mkv")) == ("a_confirmer", 1)


def test_fiche_introuvable(tmdb):
    assert _resume(_chercher(f"Inconnu.2001.{_Q}.mkv")) == ("absent", None)


@pytest.mark.parametrize("code, etat", [(429, "limite"), (500, "panne"), (401, "panne")])
def test_429_et_panne_ne_sont_jamais_surs(tmdb, code, etat):
    tmdb.ajouter(1, "Heat", 1995)
    tmdb.code = code
    assert _resume(_chercher(f"Heat.1995.{_Q}.mkv")) == (etat, None)
    assert _resume(_chercher("Heat.{tmdb-1}.mkv")) == (etat, 1)


def test_apres_un_429_plus_rien_n_est_demande(tmdb):
    import threading
    limite = threading.Event()
    tmdb.code = 429
    tmdb_search.numero_du_film("Heat.1995.mkv", "movie", limite)
    tmdb.appels.clear()
    assert tmdb_search.numero_du_film("Ronin.1998.mkv", "movie", limite)["etat"] == "limite"
    assert tmdb.appels == []


def test_numero_ecrit_dans_le_fichier(tmdb):
    tmdb.ajouter(949, "Heat", 1995)
    assert _resume(_chercher("Nimporte.{tmdb-949}.mkv")) == ("sur", 949)
    assert _resume(_chercher("Nimporte.{tmdb-5}.mkv")) == ("invalide", 5)


def test_numero_saisi_film_seulement(tmdb):
    import threading
    tmdb.ajouter(1, "Heat", 1995)
    tmdb.ajouter(2, "Une Série", 1995, genre="tv")
    saisi = lambda n: _resume(tmdb_search.numero_saisi(n, "movie", threading.Event()))
    assert saisi(1) == ("a_confirmer", 1)
    assert saisi(99) == ("invalide", 99)
    assert saisi(2) == ("invalide", 2)          # série seulement : jamais de repli sur /tv
    assert saisi("1") == ("absent", None) and saisi(0) == ("absent", None)
    assert not [c for c, _p in tmdb.appels if c.startswith("tv/")]


def test_open_season_2_est_un_film(tmdb):
    tmdb.ajouter(1, "Open Season", 2006)
    tmdb.ajouter(2, "Open Season 2", 2008)
    assert _resume(_chercher(f"Open.Season.2.2008.{_Q}.mkv")) == ("sur", 2)


def test_l_analyse_ne_cherche_rien_pour_une_collection(tmdb):
    tmdb.ajouter(1, "Saga", 2001)
    evenements = []
    items = [{"name": "Saga", "type": "collection", "status": "pending"}]
    tmdb_search.enrich_items_with_tmdb(
        items, socketio=SimpleNamespace(emit=lambda *a: evenements.append(a)))
    assert "tmdb_id" not in items[0] and tmdb.appels == [] and evenements == []


# ── /api/normalize ───────────────────────────────────────────────────────────

def _video(chemin: Path) -> str:
    chemin.parent.mkdir(parents=True, exist_ok=True)
    chemin.write_bytes(b"x" * 1024)
    return str(chemin)


def _collection(tmp_path, *noms, **champs):
    films = [_video(tmp_path / "Saga" / f"{n}.mkv") for n in noms]
    return {"id": "1", "name": "Saga", "path": str(tmp_path / "Saga"), "type": "collection",
            "status": "pending", "files": films, **champs}


def _normaliser(monkeypatch, item):
    pytest.importorskip("pydantic")
    from flask import Flask
    from routes import jobs
    monkeypatch.setattr(jobs, "charger_cli", lambda: None)
    monkeypatch.setattr(jobs, "_get_mediainfo", lambda item: (None, False))
    monkeypatch.setattr(jobs, "load_web_config", lambda: {})
    with Flask(__name__).test_request_context(json={"items": [item]}):
        return jobs.api_normalize_names().get_json()["items"][0]["sub_items"]


def test_fenetre_chaque_film_avec_sa_fiche_rien_du_dossier(tmp_path, monkeypatch, tmdb):
    """Cache avec numéro, année, origine et tag DOC du dossier : tout est ignoré."""
    tmdb.ajouter(1, "Amélie", 2001, pays="FR")
    tmdb.ajouter(2, "Heat", 1995, pays="US")
    item = _collection(tmp_path, f"Amélie.2001.VFF.{_Q}", f"Heat.1995.VFF.{_Q}",
                       tmdb_id=999, tmdb_year="1950", tmdb_origin="FR", tag="DOC")
    amelie, heat = _normaliser(monkeypatch, item)
    assert [_resume(s["film"]) for s in (amelie, heat)] == [("sur", 1), ("sur", 2)]
    assert [s["film"]["origine"] for s in (amelie, heat)] == ["FR", "US"]
    # VFF devient VOF pour le seul film français
    assert ".VOF." in amelie["name"] and ".VFF." in heat["name"]
    assert "DOC" not in amelie["name"] + heat["name"] and "1950" not in heat["name"]
    assert not [c for c, _p in tmdb.appels if c.endswith("/999")]


def test_fenetre_numero_change_le_nom_suit_la_nouvelle_fiche(tmp_path, monkeypatch, tmdb):
    tmdb.ajouter(1, "Heat", 1995)
    tmdb.ajouter(2, "Ronin", 1998, pays="FR")
    item = _collection(tmp_path, f"Heat.VFF.{_Q}")
    avant, = _normaliser(monkeypatch, item)
    apres, = _normaliser(monkeypatch, {**item, "numeros": {item["files"][0]: 2}})
    assert _resume(apres["film"]) == ("a_confirmer", 2)
    assert "1995" in avant["name"] and "1998" in apres["name"] and ".VOF." in apres["name"]


@pytest.mark.parametrize("noms", [
    (f"Heat.1995.{_Q}", f"Heat.1995.Making.Of.{_Q}"),        # making-of pris pour le film
    (f"Heat.1995.CD1.{_Q}", f"Heat.1995.CD2.{_Q}"),
    (f"Heat.1995.{_Q}", "Heat.1995.720p.WEB.H264-GRP"),      # deux mêmes titres
])
def test_deux_fichiers_sur_un_numero_ne_sont_pas_surs(tmp_path, monkeypatch, tmdb, noms):
    tmdb.ajouter(1, "Heat", 1995)
    item = _collection(tmp_path, *noms)
    assert [_resume(s["film"]) for s in _normaliser(monkeypatch, item)] == [("a_confirmer", 1)] * 2
    # L'un déjà envoyé : celui qui reste seul n'est pas sûr pour autant
    parti, reste = item["files"]
    seul, = _normaliser(monkeypatch, {**item, "files": [reste], "films_partis": [parti]})
    assert seul["film"]["etat"] == "a_confirmer"


def test_episode_dans_une_collection_fiche_serie(tmp_path, monkeypatch, tmdb):
    tmdb.ajouter(1, "Heat", 1995)
    tmdb.ajouter(7, "Heat", 1995, genre="tv")
    item = _collection(tmp_path, f"Heat.1995.{_Q}", f"Heat.1995.S01E02.{_Q}", f"Autre.S01E01.{_Q}")
    film, episode, introuvable = _normaliser(monkeypatch, item)
    assert (film["film"]["genre"], _resume(film["film"])) == ("movie", ("sur", 1))
    assert (episode["film"]["genre"], _resume(episode["film"])) == ("tv", ("sur", 7))
    assert introuvable["film"]["etat"] == "absent"


def test_fenetre_limite_tmdb_rend_les_lignes(tmp_path, monkeypatch, tmdb):
    tmdb.code = 429
    lignes = _normaliser(monkeypatch, _collection(tmp_path, *(f"Film{n}.2001.{_Q}" for n in range(6))))
    assert [s["film"]["etat"] for s in lignes] == ["limite"] * 6
    assert len(tmdb.appels) <= 4        # un par recherche lancée en même temps


# ── /api/jobs ────────────────────────────────────────────────────────────────

def _poster(monkeypatch, item, **champs):
    from flask import Flask
    from routes import jobs
    crees = []
    monkeypatch.setattr(jobs, "ajouter_job", lambda job, **_: crees.append(job.item))
    monkeypatch.setattr(jobs, "load_web_config", lambda: {})
    monkeypatch.setattr(jobs, "socketio", SimpleNamespace(emit=lambda *a: None))
    with Flask(__name__).test_request_context(method="POST", json={"items": [item], **champs}):
        return crees, jobs.api_create_jobs().get_json()


@pytest.mark.parametrize("force", [False, True])
def test_pas_de_numero_pas_de_job(tmp_path, monkeypatch, force):
    item = _collection(tmp_path, f"A.2001.{_Q}", f"B.2002.{_Q}", tmdb_id=555, tmdb_origin="ja",
                       tmdb_year="1999", tmdb_title="Dossier")
    a, b = item["files"]
    item["film_tmdb"] = {a: {"id": 11, "genre": "movie", "origine": "US"}}
    crees, reponse = _poster(monkeypatch, item, force=force)
    assert [(j["path"], j["tmdb_id"], j["tmdb_genre"], j["tmdb_origin"], j["tmdb_year"], j["tmdb_title"])
            for j in crees] == [(a, 11, "movie", "US", None, "")]
    assert reponse["sans_numero"] == [{"id": "1", "nom": Path(b).name, "chemin": b}]


@pytest.mark.parametrize("valeur", [
    None, 11, {}, {"id": 0, "genre": "movie"}, {"id": "11", "genre": "movie"}, {"id": True, "genre": "movie"},
    {"id": 11}, {"id": 11, "genre": "tv"},
])
def test_numero_inutilisable(tmp_path, monkeypatch, valeur):
    item = _collection(tmp_path, f"A.2001.{_Q}")
    item.update(tmdb_id=555, film_tmdb={item["files"][0]: valeur})
    crees, reponse = _poster(monkeypatch, item, force=True)
    assert crees == [] and len(reponse["sans_numero"]) == 1


def test_film_renomme_en_episode_son_numero_de_film_ne_vaut_plus(tmp_path, monkeypatch):
    item = _collection(tmp_path, f"A.2001.{_Q}")
    film = item["files"][0]
    item.update(film_names={film: f"A.S01E02.{_Q}"}, film_tmdb={film: {"id": 11, "genre": "movie"}})
    assert _poster(monkeypatch, item)[0] == []
    item["film_tmdb"][film] = {"id": 12, "genre": "tv"}
    assert [j["tmdb_genre"] for j in _poster(monkeypatch, item)[0]] == ["tv"]


# ── File d'avant, relance ────────────────────────────────────────────────────

_ANCIENNE = """
from core import job
film = str(base / "Film.mkv")
ancien = dict(id="vieux", name="Film.mkv", path=film, type="file", status="pending", seasons=[],
              files=[], film_names={}, tmdb_id=555)
neuf = {**ancien, "id": "neuf", "path": str(base / "Autre.mkv"), "tmdb_genre": "movie", "tmdb_id": 7}
for i in (ancien, neuf):
    conf.add_to_queue_state(i["id"], i)
job._restore_queue()
finir()
bilan["etats"] = {j.id: [j.status, j.detail] for j in shared._jobs.values()}
bilan["file"] = sorted(conf.load_queue_state())
bilan["lances"] = [j.id for j in shared._jobs.values() if j.runs]
bilan["masques"] = sorted(db.db_history_paths_set())
r = app.test_client().post("/api/jobs/vieux/retry", json={"force": True})
bilan["relance"] = [r.status_code, r.get_json()["error"]]
finir()
bilan["jobs_apres"] = len(shared._jobs)
"""


def test_ancienne_file_pas_lancee_release_toujours_proposee(tmp_path):
    from test_resultat import _ROUTES, _plan
    d = Dashboard(tmp_path / "d")
    try:
        d.plan(_plan("en_seed", "envoi"))
        bilan = d.executer(_ROUTES + _ANCIENNE)
    finally:
        d.nettoyer()
    assert bilan["etats"]["vieux"][0] == "cancelled" and "numéro TMDB" in bilan["etats"]["vieux"][1]
    assert bilan["lances"] == ["neuf"] and "vieux" not in bilan["file"]
    assert not [c for c in bilan["masques"] if c.endswith("Film.mkv")]
    assert bilan["relance"] == [409, "sans_numero"] and bilan["jobs_apres"] == 2


_RELANCE = """
collection = poster(element("coll", type="collection", files=[str(base / "Film.mkv")],
                            film_tmdb={str(base / "Film.mkv"): {"id": 11, "genre": "movie", "origine": "US"}}))
limite = time.time() + 20
while len(shared._jobs) < 2 and time.time() < limite:
    time.sleep(0.05)
finir()
"""


def test_le_numero_et_le_genre_arrivent_a_la_cli_relance_comprise(tmp_path):
    """Vraie file, vrai job, relance automatique : la CLI (fausse) note son environnement."""
    from test_resultat import _ROUTES, _plan
    d = Dashboard(tmp_path / "d", {"auto_retry_on_error": True, "auto_retry_max": 1})
    try:
        note = d.base / "env.txt"
        d.binaire.write_text(d.binaire.read_text(encoding="utf-8").replace(
            "import fausse_cli\n",
            f"import fausse_cli, os\nopen({str(note)!r}, 'a').write(' '.join("
            "os.environ.get(c, '-') for c in ('U3D_TMDB_ID', 'U3D_TMDB_GENRE', 'U3D_TMDB_ORIGIN')) + '\\n')\n"),
            encoding="utf-8")
        d.plan(_plan("erreur", code=1))
        d.executer(_ROUTES + _RELANCE)
        lus = note.read_text(encoding="utf-8").splitlines()
    finally:
        d.nettoyer()
    assert lus == ["11 movie US"] * 2


@pytest.mark.parametrize("genre, nom", [
    ("movie", f"Open.Season.2.2008.{_Q}"), ("tv", f"Une.Serie.2008.{_Q}"),
])
def test_la_cli_s_en_tient_au_genre_confirme(tmp_path, monkeypatch, genre, nom):
    pytest.importorskip("pydantic")
    from unit3dup.upload import UploadBot
    monkeypatch.setenv("U3D_TMDB_GENRE", genre)
    contenu = SimpleNamespace(category="tv" if genre == "movie" else "movie", display_name=nom,
                              torrent_path=str(tmp_path / f"{nom}.mkv"), torrent_name=f"{nom}.mkv")
    bot = UploadBot(content=contenu, tracker_name="gemini", cli=argparse.Namespace())
    bot.classer()
    assert contenu.category == genre and bot.film == (genre == "movie")


# ── Scan ────────────────────────────────────────────────────────────────────

def _scanner(tmp_path, monkeypatch, envoyes, **options):
    from core import scanner
    source = tmp_path / "source"
    films = [_video(source / "Saga.Pack" / f"Film.{a}.{_Q}.mkv") for a in (2001, 2002, 2003)]
    monkeypatch.setattr(scanner, "db_history_paths_set", lambda: {films[n] for n in envoyes})
    items, _err, _skip = scanner.scan_source(str(source), [], {}, **options)
    return films, items


def test_deux_films_sur_trois_deja_envoyes(tmp_path, monkeypatch):
    films, items = _scanner(tmp_path, monkeypatch, [0, 2])
    saga, = items
    assert (saga["type"], saga["files"], saga["films_partis"]) == (
        "collection", [films[1]], [films[0], films[2]])


@pytest.mark.parametrize("historique, statuts", [(False, []), (True, ["history"])])
def test_tous_les_films_envoyes(tmp_path, monkeypatch, historique, statuts):
    _films, items = _scanner(tmp_path, monkeypatch, [0, 1, 2], include_history=historique)
    assert [i["status"] for i in items] == statuts


# ── Faux « sûr » ─────────────────────────────────────────────────────────────

@pytest.mark.parametrize("suite", [
    "Making.Of", "Part.2", "The.Documentary", "Bonus.Disc", "CD2", "Making-Of", "Interview.1080p.WEB-GRP",
    "1080p.WEB.x264-CD2", "1080p-MakingOf", "1080p-Bonus", "1080p.Making.Of.2019-GRP", "EXTENDED.Making.Of.2005",
])
def test_mot_inconnu_apres_l_annee_a_confirmer(tmdb, suite):
    tmdb.ajouter(1, "Heat", 1995)
    assert _resume(_chercher(f"Heat.1995.{suite}.mkv")) == ("a_confirmer", 1)


@pytest.mark.parametrize("suite", [
    "MULTi.VFF.2160p.UHD.BluRay.REMUX.DV.HDR10+.TrueHD.Atmos.7.1.x265-TEAM",
    "VOSTFR.1080p.NF.WEB-DL.DDP5.1.H.264-TEAM",
    "TRUEFRENCH.720p.AMZN.WEBRip.10bit.AAC-GRP",
    "VFQ.1080p.BluRay.DTS-HD.MA.5.1.x264-GRP",
    "EXTENDED.REPACK.REMASTERED.4K.HDR.DSNP.LPCM.2.0.HEVC-GRP",
    "Directors.Cut.BDRip.AC3.HDLight.x264-GRP",
    "FRENCH.DVDRip.XviD-TEAM", "PROPER.MULTi.1080p.HDTV.H264-TEAM", "PAL.DVD9.MPEG2-GRP", "MULTi.1080p.CR.WEB-DL-GRP",
    "Bluray-1080p", "Remux-1080p",
])
def test_nom_courant_reste_sur(tmdb, suite):
    tmdb.ajouter(1, "Heat", 1995)
    assert _resume(_chercher(f"Heat.1995.{suite}.mkv")) == ("sur", 1)


def test_recherche_sur_plusieurs_pages_jamais_sure(tmdb):
    tmdb.ajouter(1, "Heat", 1995)
    tmdb.pages = 2
    assert _resume(_chercher(f"Heat.1995.{_Q}.mkv")) == ("a_confirmer", 1)


def test_saison_en_toutes_lettres_fiche_serie_des_l_ouverture(tmp_path, monkeypatch, tmdb):
    tmdb.ajouter(7, "Titre", 2001, genre="tv")
    ligne, = _normaliser(monkeypatch, _collection(tmp_path, "Titre.Saison.1"))
    assert "S01" in ligne["name"] and ligne["film"]["genre"] == "tv"
    assert _resume(ligne["film"]) == ("a_confirmer", 7)


@pytest.mark.parametrize("nom, genre", [
    (f"10x10.2018.{_Q}", "movie"), ("Titre 4x100 (2019)", "movie"), ("Show.1x02.1080p", "tv"),
    (f"Show.S01E02.{_Q}", "tv"),
])
def test_nxnn_suivi_d_une_annee_ou_en_tete_n_est_pas_un_episode(nom, genre):
    from routes import jobs
    assert jobs._genre_du_nom(nom) == genre


def test_doublons_les_films_partis_comptent_comme_presents():
    from core import duplicate
    trouve = ({"tracker_id": 1, "delta_pct": 0}, "duplicate")
    info, statut = duplicate._juger_collection([trouve], 2, None, 10, partis=4)
    assert (info["trouves"], info["total"], statut) == (5, 6, "duplicate_ask")
    assert duplicate._juger_collection([], 2, None, 10, partis=4) == (None, None)


# ── La fenêtre ───────────────────────────────────────────────────────────────

def test_la_fenetre_tient_le_numero_a_part():
    js = (ICI.parents[1] / "static" / "js" / "dashboard-jobs.js").read_text(encoding="utf-8")
    from routes import jobs
    assert f"const _EPISODE_NAME_RE = /{jobs._EPISODE_RE.pattern}/i;" in js
    tout = js.split("function _confirmAllDoubts()", 1)[1].split("\n}", 1)[0]
    assert "_films" not in tout
    assert "if (_filmsEnRelecture()) return;" in js
    assert 'if (!["sur", "confirme"].includes(_etatFilm(path))) return;' in js
    assert "if (_films.get(path) !== e || e.seq !== seq) return;" in js    # ancienne réponse
    for langue in ("fr", "en", "es", "it", "de"):
        textes = json.loads((ICI.parents[1] / "static" / "locales" / f"{langue}.json").read_text("utf-8"))
        for etat in ("sur", "confirme", "a_confirmer", "absent", "invalide", "panne", "limite", "relecture"):
            assert textes[f"verify.tmdb.{etat}"]
