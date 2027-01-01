"""Titres et recherche par nom, branchés dans les trois contrôles des doublons."""
import argparse
import json
import re
import sys
import threading
import time
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
import requests

sys.path.insert(0, str(Path(__file__).parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(1, str(Path(__file__).resolve().parents[2]))

import core.duplicate as dup
from core.fluide import Rythme
from core.saisons import titres
from test_comparaison import (  # noqa: F401 (_controles : fixture automatique)
    ASK, CERTAIN, NON, PACK, _GO, _controles, _local, _video, par_cli, par_nom, par_tmdb)
from test_titres import REVUE

_B = "1080p.WEB.H264-AAA"
FILM, SERIE = f".2020.{_B}", f".S01.{_B}"

# (titre local, titre du tracker, par le nom, par le numéro TMDB)
TITRES = [
    ("Long.Night.Part.1", "Long.Night.Part.2", NON, NON),
    ("Long.Night.Part.1", "Long.Night.Partie.I", CERTAIN, CERTAIN),
    ("Long.Night.Part.1", "Long.Night", ASK, CERTAIN),
    ("Harbor.Office.US", "Harbor.Office.UK", NON, CERTAIN),
    ("Harbor.Office.US", "Harbor.Office", ASK, CERTAIN),
    ("Rocky.II", "Rocky.2", CERTAIN, CERTAIN),
    ("Rocky.II", "Rocky.III", NON, NON),
    ("Fast.&.Furious", "Fast.and.Furious", CERTAIN, CERTAIN),
    ("L.Été.Indien", "L'Ete.Indien", CERTAIN, CERTAIN),
    ("Cœur", "Coeur", CERTAIN, CERTAIN),
    ("Battante", "Overcomer", NON, CERTAIN),
    ("Aliens", "Alien", NON, CERTAIN),
]


@pytest.mark.parametrize("fin", [FILM, SERIE], ids=["film", "serie"])
@pytest.mark.parametrize("a, b, nom, tmdb", TITRES)
def test_trois_controles(tmp_path, monkeypatch, a, b, nom, tmdb, fin):
    for i, (ici, la) in enumerate(((a, b), (b, a))):
        item = _local(tmp_path / str(i), ici + fin, 8)
        release = (la + fin, 8.01, {})
        assert (par_tmdb(item, release), par_nom(item, release), par_cli(item, release)) == (tmdb, nom, nom != NON)
        monkeypatch.setenv("U3D_TMDB_ID", "7")      # la CLI lancée par le dashboard
        assert par_cli(item, release) == (tmdb != NON)
        monkeypatch.delenv("U3D_TMDB_ID")


@pytest.mark.parametrize("local, distant, attendu", [
    ("Harbor.Office.US.S01E05", "Harbor.Office.US.S01", PACK),
    ("Harbor.Office.US.S01E05", "Harbor.Office.S01", ASK),       # le pack d'une autre série ?
    ("Harbor.Office.US.S01E05", "Harbor.Office.UK.S01", NON),
])
def test_episode_et_pack(tmp_path, local, distant, attendu):
    item = _local(tmp_path, f"{local}.{_B}", 1)
    release = (f"{distant}.{_B}", 20, {})
    assert (par_nom(item, release), par_cli(item, release)) == (attendu, attendu != NON)
    if attendu == ASK:
        assert _chercher(item, [release])[1]["raison"] == "titre_incertain"


@pytest.mark.parametrize("ligne", REVUE)
def test_paires_de_la_relecture(tmp_path, ligne):
    """Les paires reconnues avant (« * ») le restent, « autre » n'est jamais signalé, « doute » jamais certain."""
    a, b, attendu, *reconnue = ligne.split("|")
    if "One.Piece" in ligne:
        pytest.skip("numéros d'épisode : jugés par comparaison.py")
    item = _local(tmp_path, f"{a}.{_B}", 8)
    trouve = par_nom(item, (f"{b}.{_B}", 8.01, {}))
    if attendu == titres().AUTRE:
        assert trouve == NON
    if reconnue:
        assert trouve != NON
    if attendu == titres().DOUTE:
        assert trouve != CERTAIN


def test_meme_nom_ou_meme_fichier_avant_le_titre(tmp_path):
    item = _local(tmp_path, f"Long.Night.Part.1{FILM}", 1)
    octets = Path(item["path"]).stat().st_size
    fichier = {"files": [{"name": f"Long.Night.Part.1{FILM}.mkv", "size": octets}]}
    assert par_nom(item, (f"Long.Night.Part.1{FILM}", 1, {})) == CERTAIN
    autre = (f"Long.Night.Part.2{FILM}", 1, fichier)
    assert (par_nom(item, autre), par_tmdb(item, autre), par_cli(item, autre)) == (CERTAIN, CERTAIN, True)


# ── Faux tracker : cherche les mots dans l'ordre, 100 lignes au plus ─────────

def _reponses(releases, demandes, reponses=()):
    """``reponses[n]`` : code HTTP ou exception à la place de la page de la demande n."""
    def get(url, headers=None, params=None, timeout=None):
        mots = params["name"]
        demandes.append(mots)
        sort = reponses[len(demandes) - 1] if len(demandes) <= len(reponses) else 200
        if isinstance(sort, Exception):
            raise sort
        reponse = MagicMock(status_code=sort, url=url, headers={"Retry-After": "7"})
        if sort >= 400:
            reponse.raise_for_status.side_effect = requests.exceptions.HTTPError(response=reponse)
        motif = ".*".join(map(re.escape, mots.lower().split()))
        reponse.json.return_value = {"data": [
            {"id": i, "attributes": {"name": nom, "size": int(go * _GO), **attributs}}
            for i, (nom, go, attributs) in enumerate(releases, 1) if re.search(motif, nom.lower())][:100]}
        return reponse
    return get


def _tracker(*args):
    return patch.object(requests, "get", side_effect=_reponses(*args))


def _chercher(item, releases, reponses=(), **options):
    demandes = []
    with _tracker(releases, demandes, reponses):
        trouve, info = dup.gemini_duplicate_check(item["path"], "gemini", **options)
    return trouve, info, demandes


def _cli(item, releases, reponses=(), **args):
    from unit3dup.duplicate import Duplicate
    demandes = []
    controle = Duplicate(dup._media_for_scan_path(item["path"]), "gemini",
                         argparse.Namespace(**{"notitle": None, **args}))
    with _tracker(releases, demandes, reponses), patch.object(controle, "_print_output"), \
            patch.object(controle, "user_choose", return_value=True):
        return controle.process(), demandes


@pytest.mark.parametrize("fin", [FILM, SERIE], ids=["film", "serie"])
@pytest.mark.parametrize("a, b", [
    ("The.Matrix", "Matrix"), ("Fast.&.Furious", "Fast.and.Furious"), ("Rocky.II", "Rocky.2"),
    ("Rambo.II.La.Mission", "Rambo.2.La.Mission"), ("L.Ete.Indien", "L'Ete.Indien"), ("Coeur", "Cœur"),
    ("Long.Night.Partie.1", "Long.Night.Part.I"), ("Harbor.Office.US", "Harbor.Office"),
])
def test_vrais_doublons_trouves_par_la_recherche(tmp_path, a, b, fin):
    for i, (ici, la) in enumerate(((a, b), (b, a))):
        if la == "Cœur":        # tracker qui ne sait pas que œ = oe : limite connue
            continue
        item = _local(tmp_path / str(i), ici + fin, 8)
        releases = [(la + fin, 8.01, {})]
        assert _chercher(item, releases)[0] and _cli(item, releases)[0]


def test_accents_du_titre_en_seconde_recherche(tmp_path):
    """La recherche large est sans accents : le tracker peut les distinguer."""
    item, releases = _local(tmp_path, f"Amélie{FILM}", 8), [(f"Amélie{FILM}", 8, {})]
    trouve, _, demandes = _chercher(item, releases)
    assert trouve and demandes == ["amelie", "Amélie"]
    assert _cli(item, releases) == (True, ["amelie", "Amélie"])


def _page_pleine(derniere):
    return [(f"Long.Night.{n}.2001.{_B}", 8, {}) for n in range(3, 103)] + [derniere]


def test_page_pleine(tmp_path):
    """Le doublon est après la centième ligne : le titre tel qu'écrit le retrouve."""
    item = _local(tmp_path, f"Long.Night.Part.2{FILM}", 8)
    releases = _page_pleine((f"Long.Night.Part.2{FILM}", 8, {}))
    trouve, info, demandes = _chercher(item, releases)
    assert trouve and info["tracker_id"] == 101 and demandes == ["long night", "Long Night Part 2"]
    assert _cli(item, releases) == (True, demandes)


def test_page_pleine_sans_release_en_double(tmp_path):
    """Trouvée par les deux recherches, une release n'est montrée qu'une fois."""
    item = _local(tmp_path, f"Long.Night.Part.2{FILM}", 8)
    releases = [(f"Long.Night.Part.2{FILM}", 8, {})] + _page_pleine((f"Long.Night.Part.2{FILM}", 8.3, {}))
    _, info, demandes = _chercher(item, releases)
    assert len(demandes) == 2 and sorted(m["tracker_id"] for m in info["matches"]) == [1, 102]


def test_une_seule_recherche_si_elle_suffit(tmp_path):
    item = _local(tmp_path, f"The.Matrix{FILM}", 8)
    releases = [(f"Matrix{FILM}", 8.01, {})]
    assert _chercher(item, releases)[2] == ["matrix"] and _cli(item, releases)[1] == ["matrix"]
    # Rien de plus à chercher : le titre s'écrit d'une seule façon
    assert _chercher(_local(tmp_path / "b", f"Long.Night{FILM}", 8), [])[2] == ["long night"]


@pytest.mark.parametrize("sort, erreur", [
    (429, dup.RateLimitError), (500, ConnectionError), (401, ConnectionError),
    (requests.exceptions.ReadTimeout("x"), ConnectionError),
])
def test_panne_de_la_seconde_recherche(tmp_path, sort, erreur):
    item = _local(tmp_path, f"The.Matrix{FILM}", 8)
    with pytest.raises(erreur):
        _chercher(item, [], (200, sort))
    if sort == 401:
        with pytest.raises(dup.CleRefusee):
            _chercher(item, [], (200, 401), demande=True)


def test_seconde_recherche_en_429_dans_le_tableau(tmp_path):
    """La ligne reste non vérifiée, l'attente demandée est gardée, rien n'est mis en mémoire."""
    item = _local(tmp_path, f"The.Matrix{FILM}", 8)
    del item["tmdb_id"]
    rythme, demandes = Rythme(), []
    with _tracker([], demandes, (200, 429)), patch.object(dup, "default_tracker_name", return_value="gemini"):
        (ligne,), limite, chemins = dup.apply_duplicate_checks([item], rythme=rythme)
        assert limite and chemins == [item["path"]] and ligne["dup_non_verifie"]
        assert (rythme.attente, rythme.reussites) == (7, 0) and len(demandes) == 2
        rythme.espace = 0
        (ligne,), limite, _ = dup.apply_duplicate_checks([ligne], rythme=rythme)
    assert not limite and "dup_non_verifie" not in ligne and len(demandes) == 4


def test_arret_avant_la_seconde_recherche(tmp_path):
    item, demandes = _local(tmp_path, f"The.Matrix{FILM}", 8), []
    with _tracker([], demandes), pytest.raises(ConnectionError):
        dup.gemini_duplicate_check(item["path"], "gemini", passer=lambda: False)
    assert demandes == ["matrix"]


def test_cli_seconde_recherche_en_429(tmp_path):
    item = _local(tmp_path, f"The.Matrix{FILM}", 8)
    with patch("time.sleep") as pause:
        assert _cli(item, [], (200, 429)) == (False, ["matrix", "The Matrix", "The Matrix"])
    pause.assert_called_once_with(60)


@pytest.mark.parametrize("reponses", [(500,), (200, 500)])
def test_cli_panne_jamais_aucun_doublon(tmp_path, reponses):
    item = _local(tmp_path, f"The.Matrix{FILM}", 8)
    with pytest.raises(Exception):
        _cli(item, [], reponses)


def test_429_ailleurs_suspend_la_seconde_recherche(tmp_path):
    """Un 429 reçu par une autre ligne : la seconde recherche ne part pas, rien n'est mémorisé."""
    item = _local(tmp_path, f"The.Matrix{FILM}", 8)
    autre = _local(tmp_path / "b", f"Long.Night{FILM}", 8)
    del item["tmdb_id"], autre["tmdb_id"]
    refuse, demandes = threading.Event(), []
    normal = _reponses([], demandes)

    def get(url, headers=None, params=None, timeout=None):
        if params["name"] == "long night":
            reponse = MagicMock(status_code=429, url=url, headers={})
            refuse.set()
            return reponse
        refuse.wait(5)
        time.sleep(0.2)
        return normal(url, headers, params, timeout)

    rythme = Rythme()
    with patch.object(requests, "get", side_effect=get), patch.object(dup, "default_tracker_name", return_value="gemini"):
        lignes, limite, chemins = dup.apply_duplicate_checks([item, autre], rythme=rythme)
    assert limite and demandes == ["matrix"] and sorted(chemins) == sorted([item["path"], autre["path"]])
    assert all(ligne["dup_non_verifie"] for ligne in lignes) and rythme.echecs == 0


# ── Vrais doublons perdus à la relecture ─────────────────────────────────────

@pytest.mark.parametrize("local, distant", [
    *((f"Inception.{ident}.(2010).{_B}", f"Inception.2010.{_B}") for ident in (
        "{tmdb-27205}", "[tmdbid-27205]", "[tmdbid=27205]", "(tvdb-27205)", "{imdb-tt1375666}", "{tmdb.27205}",
        "{tmdb 27205}")),
    (f"Long.Night.{{tvdb-1234}}.S01E05.{_B}", f"Long.Night.S01E05.{_B}"),
    *((f"Film.Titre.{tag}-AAA", f"Film.Titre.2010.{tag}-AAA") for tag in (
        "TVRip.x264", "VHSRip.x264", "SATRip.x264", "HDCAM.x264", "PDTV.x264", "SDTV.x264", "DVB.x264", "DVDSCR.x264",
        "DVD9.MPEG2", "DVD5.MPEG2", "PAL.DVD9", "NTSC.DVD9", "FHD.x264", "XviD", "DivX", "VOD.x264", "mHD.x264",
        "PPV.x264", "WORKPRINT.x264")),
    (f"www.site.com - Inception 2010 {_B}", f"Inception.2010.{_B}"),
    (f"1x01.{_B}", f"S01E01.{_B}"),       # sans titre : la comparaison d'avant
])
def test_vrais_doublons_de_la_relecture(tmp_path, local, distant):
    for i, (ici, la) in enumerate(((local, distant), (distant, local))):
        item = _local(tmp_path / str(i), ici, 8)
        trouve, _, demandes = _chercher(item, [(la, 8.05, {})])
        assert trouve and len(demandes) <= 2
        trouve, demandes = _cli(item, [(la, 8.05, {})])
        assert trouve and len(demandes) <= 2


@pytest.mark.parametrize("a, b", [
    ("21.Jump.Street", "22.Jump.Street"), ("101.Dalmatians", "102.Dalmatians"),
    ("Long.Night.2", "Long.Night"), ("Che.Part.One.2008", "Che.Part.Two.2008"), ("The.Office.US.S01", "The.Office.UK.S01"),
    ("Aliens", "Alien"), ("Extras.S01", "Multi.S01"), ("Vikings.Valhalla.S01", "Vikings.S01"),
])
def test_le_filet_ne_ramene_pas_de_faux_doublon(tmp_path, a, b):
    for i, (ici, la) in enumerate(((a, b), (b, a))):
        item = _local(tmp_path / str(i), f"{ici}.{_B}", 8)
        release = (f"{la}.{_B}", 8.05, {})
        assert par_nom(item, release) == NON and not par_cli(item, release)


# ── Titre choisi, dossier de la série ────────────────────────────────────────

def test_notitle(tmp_path):
    item = _local(tmp_path, f"Nom.Perdu.S01.{_B}", 8)
    releases = [(f"Long.Night.S01.{_B}", 8.01, {})]
    assert _cli(item, releases, notitle="Long Night") == (True, ["long night"])
    assert not _cli(item, releases)[0]


def test_notitle_complete_par_le_disque(tmp_path):
    item = _local(tmp_path, f"Long.Night.Part1{FILM}", 8)
    assert not _cli(item, [(f"Long.Night.Part.2{FILM}", 8, {})], notitle="Long Night")[0]


def test_dossier_de_la_serie(tmp_path):
    saison = tmp_path / "Long Night (2020)" / "Saison 1"
    _video(saison / f"Long.Night.S01E01.{_B}.mkv", 8)
    item = {"path": str(saison)}
    releases = [("Long.Night.S01.WEB-BBB", 8.01, {}), ("Autre.Titre.S01.WEB-BBB", 8.01, {})]
    trouve, info, demandes = _chercher(item, releases)
    assert trouve and [m["tracker_id"] for m in info["matches"]] == [1] and demandes == ["long night"]
    assert _cli(item, releases) == (True, ["long night"])
    # Le dossier source n'est jamais un dossier de série
    with patch.object(dup, "load_web_config", return_value={"source_folder": str(saison.parent)}):
        assert not _chercher(item, releases)[0]


def test_jeux_et_documents_inchanges(tmp_path):
    from unit3dup.duplicate import Duplicate
    item = _local(tmp_path, f"The.Matrix{FILM}", 8)
    controle = Duplicate(dup._media_for_scan_path(item["path"]), "gemini", argparse.Namespace(notitle=None))
    controle.category, demandes = "game", []
    with _tracker([], demandes):
        assert controle.process() is False
    assert demandes == ["The Matrix"]


def test_raison_affichee():
    web = Path(__file__).resolve().parents[1] / "static"
    assert "titre_incertain:" in (web / "js" / "dashboard-scan.js").read_text(encoding="utf-8")
    for langue in ("fr", "en", "es", "it", "de"):
        textes = json.loads((web / "locales" / f"{langue}.json").read_text(encoding="utf-8"))
        assert textes["jobs.duplicate.reason.uncertain_title"]
