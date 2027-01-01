# -*- coding: utf-8 -*-
"""« & » du titre : « et » pour une production française, « and » sinon."""
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

ICI = Path(__file__).resolve()
sys.path[:0] = [str(ICI.parent), str(ICI.parents[1]), str(ICI.parents[2])]

from test_collections_tmdb import FauxTMDB, _collection  # noqa: E402
from test_noms_saisons import _bot, _contenu, _video  # noqa: E402
from test_titres import MEME, _comparer  # noqa: E402
from unit3dup.release_normalizer import normalize_release_name  # noqa: E402

_Q = "1080p.WEB.DDP2.0.H265-ABC"
_DUO = "Alban.&.Mary.Line.Juste.Pour.Rire.2026"


@pytest.fixture()
def tmdb(monkeypatch):
    return FauxTMDB(monkeypatch)


@pytest.mark.parametrize("nom, francais, attendu", [
    (f"{_DUO}.VFF.{_Q}", True, "Alban.et.Mary.Line."),
    (f"{_DUO}.VOF.{_Q}", False, "Alban.et.Mary.Line."),          # VOF écrit : preuve suffisante
    (f"{_DUO}.MULTi.VOF.{_Q}", False, "Alban.et.Mary.Line."),
    (f"Tom.&.Lola.S01E02.VFF.{_Q}", True, "Tom.et.Lola.S01E02."),
    (f"{_DUO}.VFF.{_Q}", False, "Alban.and.Mary.Line."),         # aucune preuve
    (f"Deadpool.&.Wolverine.2024.MULTi.VFF.{_Q}", False, "Deadpool.and.Wolverine."),
    (f"Love.&.Death.2024.VOF.{_Q}", True, "Love.and.Death."),    # titre anglais
    (f"Tom.and.Lola.2024.VOF.{_Q}", True, "Tom.and.Lola."),      # déjà écrit : gardé
    (f"Black.&.Mortimer.2024.VFF.{_Q}", True, "Black.et.Mortimer."),
    (f"Rock.&.Roll.2024.VOF.{_Q}", True, "Rock.and.Roll."),
    (f"R&B.Story.2024.VOF.{_Q}", True, "RandB.Story."),
])
def test_nom_normalise(nom, francais, attendu):
    assert normalize_release_name(nom, francais=francais).startswith(attendu)


def test_titre_pris_du_dossier_de_serie():
    nom = normalize_release_name(f"Saison.1.VFF.{_Q}", torrent_pack=True, series_folder="Tom & Lola",
                                 francais=True)
    assert nom.startswith("Tom.et.Lola.S01.")


def _fenetre(monkeypatch, item):
    pytest.importorskip("pydantic")
    from flask import Flask
    from routes import jobs
    monkeypatch.setattr(jobs, "charger_cli", lambda: None)
    monkeypatch.setattr(jobs, "_get_mediainfo", lambda item: (None, False))
    monkeypatch.setattr(jobs, "load_web_config", lambda: {})
    with Flask(__name__).test_request_context(json={"items": [item]}):
        return jobs.api_normalize_names().get_json()["items"][0]


def _envoi(monkeypatch, chemin, origine, env):
    for var in ("U3D_CUSTOM_RELEASE_NAME", "U3D_CUSTOM_NAME_MAP", "U3D_TMDB_ORIGIN", "U3D_SOURCE_FOLDERS"):
        monkeypatch.delenv(var, raising=False)
    if env:
        monkeypatch.setenv("U3D_TMDB_ORIGIN", env)
    contenu = _contenu(chemin)
    contenu._media_file = SimpleNamespace(info="", is_silent=False)
    bot = _bot(contenu)
    bot.origine = origine
    return bot.normalize_release_name(chemin.stem)


@pytest.mark.parametrize("pays, attendu", [
    ("FR", f"Alban.et.Mary.Line.Juste.Pour.Rire.2026.VOF.{_Q}"),
    ("US", f"Alban.and.Mary.Line.Juste.Pour.Rire.2026.VFF.{_Q}"),
])
def test_meme_nom_dans_la_fenetre_et_a_l_envoi(tmp_path, monkeypatch, tmdb, pays, attendu):
    tmdb.ajouter(7, "Alban & Mary Line : Juste Pour Rire", 2026, pays=pays)
    film = tmp_path / f"{_DUO}.VFF.{_Q}.mkv"
    film.write_bytes(b"x")
    assert _envoi(monkeypatch, film, "", pays) == attendu        # lancé par le dashboard
    assert _envoi(monkeypatch, film, pays, "") == attendu        # origine lue sur la fiche
    ligne = _fenetre(monkeypatch, {"id": "1", "name": film.stem, "path": str(film), "type": "file",
                                   "tmdb_id": 7, "tmdb_origin": pays})
    assert ligne["normalized"] == attendu


@pytest.mark.parametrize("pays", ["", "CA"])
def test_vof_ecrit_suffit_meme_si_la_fiche_ne_dit_pas_france(tmp_path, monkeypatch, tmdb, pays):
    """La fenêtre prend alors le titre anglais de TMDB : son « & » suit la même règle."""
    tmdb.ajouter(7, "Alban & Mary Line : Juste Pour Rire", 2026, pays=pays)
    film = tmp_path / f"{_DUO}.VOF.{_Q}.mkv"
    film.write_bytes(b"x")
    attendu = f"Alban.et.Mary.Line.Juste.Pour.Rire.2026.VOF.{_Q}"
    assert _envoi(monkeypatch, film, pays, "") == attendu
    ligne = _fenetre(monkeypatch, {"id": "1", "name": film.stem, "path": str(film), "type": "file",
                                   "tmdb_id": 7, "tmdb_origin": pays})
    assert ligne["normalized"] == attendu


def test_collection_chaque_film_selon_sa_fiche(tmp_path, monkeypatch, tmdb):
    tmdb.ajouter(1, "Tom & Lola", 2001, pays="FR")
    tmdb.ajouter(2, "Hobbs & Shaw", 2019, pays="US")
    item = _collection(tmp_path, f"Tom.&.Lola.2001.VFF.{_Q}", f"Hobbs.&.Shaw.2019.VFF.{_Q}")
    noms = sorted(s["name"] for s in _fenetre(monkeypatch, item)["sub_items"])
    assert noms[0].startswith("Hobbs.and.Shaw.") and noms[1].startswith("Tom.et.Lola.")


def test_integrale_chaque_saison(tmp_path, monkeypatch):
    dossier = tmp_path / f"Tom.&.Lola.INTEGRALE.VFF.{_Q}"
    for n in (1, 2):
        _video(dossier / f"Tom.&.Lola.S0{n}.VFF.{_Q}" / f"Tom.&.Lola.S0{n}E01.VFF.{_Q}.mkv")
    ligne = _fenetre(monkeypatch, {"id": "1", "name": dossier.name, "path": str(dossier),
                                   "type": "integrale", "tmdb_origin": "FR"})
    noms = [ligne["normalized"], *(s["name"] for s in ligne["sub_items"])]
    assert len(noms) > 1 and all(n.startswith("Tom.et.Lola.") for n in noms), noms


@pytest.mark.parametrize("autre", ["&", "and"])
def test_doublons_les_trois_ecritures_se_valent(autre):
    assert _comparer("Tom.et.Lola.2024", f"Tom.{autre}.Lola.2024", "film") == MEME
