# -*- coding: utf-8 -*-
"""Noms d'upload des séries : épisode rangé dans un dossier de saison, dossier
« Saison 1 » sans titre, saison 0, « Season 1 », « S01.INTEGRALE »."""
import argparse
import os
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

WEB = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(WEB), str(WEB.parent)]
os.environ.setdefault("UNIT3DUP_CONFIG_ROOT", __import__("tempfile").mkdtemp())

from common.utility import ManageTitles  # noqa: E402
from core.scanner import scan_source  # noqa: E402
from unit3dup.media_manager.ContentManager import ContentManager  # noqa: E402
from unit3dup.release_normalizer import (  # noqa: E402
    normalize_release_name as normalize, series_folder_name,
)
from unit3dup.upload import UploadBot  # noqa: E402

_QUEUE = "FRENCH.1080p.WEB.H264-GRP"


def _video(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"x" * 1024)
    return path


def _contenu(path: Path):
    mode = "folder" if path.is_dir() else "man"
    cli = argparse.Namespace(force=None)
    return ContentManager(path=str(path), mode=mode, cli=cli).process()[0]


def _champs(content):
    """season_number et episode_number tels qu'envoyés au tracker."""
    bot = UploadBot.__new__(UploadBot)
    bot.content = content
    bot.cli = SimpleNamespace(personal=False, scan=None)
    bot.tracker_name = "GEMINI"
    bot.tracker = SimpleNamespace(data={})
    bot.tracker_data = SimpleNamespace(
        category={}, resolution={"1080p": 3, "altro": 10}, type_id={}, video_type=lambda _: 4,
        video_supports=lambda _: ["WEB"])
    bot.normalize_release_name = lambda name: name
    content._resolution = "1080p"
    bot.data(1, 0, "", SimpleNamespace(mediainfo="", description="", is_hd=0))
    return bot.tracker.data.get("season_number"), bot.tracker.data.get("episode_number")   # absents hors série


# ── Épisode seul dans un dossier de saison ────────────────────────────────────

@pytest.mark.parametrize("saison", ["Saison_02", "Saison 2", "Season 2", "S02"])
@pytest.mark.parametrize("en_dossier", [False, True])
def test_episode_dans_un_dossier_de_saison(tmp_path, saison, en_dossier):
    nom = f"Show.S02E05.{_QUEUE}"
    dossier = tmp_path / "Show" / saison
    if en_dossier:
        _video(dossier / nom / f"{nom}.mkv")
        content = _contenu(dossier / nom)
    else:
        content = _contenu(_video(dossier / f"{nom}.mkv"))
    assert content.torrent_pack is False
    assert _champs(content) == (2, 5)


@pytest.mark.parametrize("saison", [f"Show.S02.{_QUEUE}", "Saison 2", "Season_2", "S02"])
def test_un_pack_de_saison_reste_un_pack(tmp_path, saison):
    _video(tmp_path / saison / f"Show.S02E01.{_QUEUE}.mkv")
    content = _contenu(tmp_path / saison)
    assert content.torrent_pack is True
    assert _champs(content) == (2, 0)


def test_un_dossier_parent_ne_fait_pas_un_pack(tmp_path):
    video = _video(tmp_path / "Show.S02" / f"Show.205.{_QUEUE}.mkv")
    assert _contenu(video).torrent_pack is False


# ── Saison 0, Season, S01.INTEGRALE ───────────────────────────────────────────

def test_episode_special(tmp_path):
    content = _contenu(_video(tmp_path / f"Show.S00E03.{_QUEUE}.mkv"))
    assert content.category == "tv"
    assert _champs(content) == (0, 3)


def test_pack_de_speciaux(tmp_path):
    nom = f"Show.S00.{_QUEUE}"
    _video(tmp_path / nom / f"Show.S00E01.{_QUEUE}.mkv")
    content = _contenu(tmp_path / nom)
    assert content.category == "tv" and content.torrent_pack
    assert _champs(content) == (0, 1)
    assert normalize(nom, torrent_pack=True).startswith("Show.S00.COMPLETE.")


def test_deux_speciaux_differents_ne_sont_pas_des_doublons():
    from unit3dup.duplicate import CompareTitles
    compare = CompareTitles.__new__(CompareTitles)
    compare.content_file = SimpleNamespace(guessit_season=0, guessit_episode=3)
    compare.tracker_file = SimpleNamespace(guessit_season=0, guessit_episode=5)
    assert compare.same_season() is False


def test_pack_de_speciaux_deja_sur_le_tracker(tmp_path, monkeypatch):
    from core import duplicate
    nom = f"Show.S00.{_QUEUE}"
    _video(tmp_path / nom / f"Show.S00E01.{_QUEUE}.mkv")
    distant = {"tracker_id": 1, "name": "Show.S00.COMPLETE.VFF.1080p.WEB.H264-GRP",
               "resolution": "1080p", "type": "", "tag": "GRP", "size_gb": 1024 / 1024**3,
               "season": 0, "episode": 1, "codec": "h264"}
    monkeypatch.setattr(duplicate, "gemini_releases_for_tmdb_id", lambda *a, **k: [distant])
    monkeypatch.setattr(duplicate, "_get_local_size_gb", lambda _: 5.0)
    distant["size_gb"] = 5.0
    item = {"tmdb_id": 7, "type": "season", "season_num": 0, "status": "pending",
            "path": str(tmp_path / nom), "name": nom, "tag": "GRP",
            "resolution": "1080p", "source_type": "Web", "encoding": "H.264"}
    duplicate._phase4_enrich_releases([item], "GEMINI", 10.0, 1.0, pending_only=False)
    assert item["status"] == "duplicate"


@pytest.mark.parametrize("marque", ["Season.1", "Season 1", "Saison.1"])
def test_season_comme_saison(marque):
    assert normalize(f"Show.{marque}.{_QUEUE}", torrent_pack=True).startswith("Show.S01.COMPLETE")


def test_season_suivi_d_une_annee_reste_un_titre():
    assert "S02" not in normalize(f"Open.Season.2.2008.{_QUEUE}")


@pytest.mark.parametrize("marque", ["S01.INTEGRALE", "S01.INTÉGRALE", "Saison.1.INTEGRALE"])
def test_une_saison_n_est_pas_une_integrale(tmp_path, marque):
    nom = f"Show.{marque}.{_QUEUE}"
    attendu = normalize(f"Show.S01.COMPLETE.{_QUEUE}", torrent_pack=True)
    assert normalize(nom, torrent_pack=True) == attendu
    _video(tmp_path / nom / f"Show.S01E01.{_QUEUE}.mkv")
    assert _champs(_contenu(tmp_path / nom)) == (1, 0)
    rules = {"integrale": {"enabled": True}, "complete_or_season": {"enabled": True}}
    items, _, _ = scan_source(str(tmp_path), [], rules)
    assert [(i["type"], i["season_num"]) for i in items] == [("season", 1)]


@pytest.mark.parametrize("marque", ["INTEGRALE", "S01-S05.INTEGRALE", "Saisons.1.a.5.INTEGRALE"])
def test_plusieurs_saisons_restent_une_integrale(tmp_path, marque):
    nom = f"Show.{marque}.{_QUEUE}"
    assert "iNTEGRALE" in normalize(nom, torrent_pack=True)
    _video(tmp_path / nom / f"Show.S01E01.{_QUEUE}.mkv")
    assert _champs(_contenu(tmp_path / nom)) == (0, 0)
    items, _, _ = scan_source(str(tmp_path), [], {"integrale": {"enabled": True}})
    assert items[0]["type"] == "integrale"


# ── Dossier de saison sans titre : le dossier de série ────────────────────────

def _serie(racine: Path, serie: str, saison: str = "Saison 1", video: str = "S01E01") -> Path:
    _video(racine / serie / saison / f"{video}.mkv")
    return racine / serie / saison


@pytest.mark.parametrize("serie, saison, video, attendu", [
    # Preuve par les vidéos
    ("Breaking Bad", "Saison 1", "Breaking.Bad.S01E01", "Breaking.Bad.S01.COMPLETE"),
    ("X-Men", f"S01.{_QUEUE}", "X-Men.S01E01", "X-Men.S01.COMPLETE"),
    ("Marvel's Show", "S01", "Marvels.Show.2015.S01E01", "Marvels.Show.S01.COMPLETE"),
    # Preuve par l'année ou l'identifiant du dossier
    ("Breaking Bad (2008)", "S01", "S01E01", "Breaking.Bad.2008.S01.COMPLETE"),
    ("Breaking Bad {tmdb-1396}", "S01", "S01E01", "Breaking.Bad.S01.COMPLETE"),
])
def test_titre_du_dossier_de_serie(tmp_path, serie, saison, video, attendu):
    dossier = _serie(tmp_path / "source", serie, saison, video)
    trouve = series_folder_name(str(dossier), [str(tmp_path / "source")])
    assert trouve == serie
    nom = normalize(saison.replace(" ", "."), torrent_pack=True,
                    parent_names=[serie], series_folder=trouve)
    assert nom.startswith(attendu)
    assert not nom.endswith("-Men")


@pytest.mark.parametrize("parent, video", [
    # Ni année ni identifiant, et aucune vidéo ne porte le nom du dossier
    *[(p, v) for p in ("Plex", "qbittorrent", "Terminé", "Stockage", "HDD1", "Sonarr", "The IT Crowd")
      for v in ("S01E01", "Show.S01E01")],
    ("Show", "01"),
    # Une année ne suffit pas à un rangement ou à un nom de release
    ("Séries (2024)", "S01E01"), ("2024", "S01E01"), ("(2024)", "S01E01"),
    (f"Show.{_QUEUE} (2024)", "S01E01"), ("Cosmos 1999", "S01E01"),
])
def test_sans_preuve_rien_n_est_invente(tmp_path, parent, video):
    assert series_folder_name(str(_serie(tmp_path, parent, video=video))) is None


def test_en_cas_de_doute_rien_n_est_invente(tmp_path):
    saison = _serie(tmp_path / "source", "Show", video="Show.S01E01")
    assert series_folder_name(str(saison)) == "Show"
    assert series_folder_name(str(saison), [str(tmp_path / "source" / "Show")]) is None
    _video(tmp_path / "source" / "Show" / "Autre.Chose" / "a.mkv")
    assert series_folder_name(str(saison)) is None
    # Le nom porte déjà un titre, ou ne commence pas par la saison
    autre = _serie(tmp_path / "b", "Show", "Autre.S01", "Show.S01E01")
    assert series_folder_name(str(autre)) is None
    nom = normalize(f"Saison.1.Lost.{_QUEUE}", torrent_pack=True, series_folder="Show")
    assert nom.startswith("Lost.")


@pytest.mark.parametrize("serie, attendu", [
    ("Breaking Bad (2008)", "Breaking.Bad.2008.S01."),
    ("Breaking Bad", "Breaking.Bad.S01."),
])
def test_meme_nom_a_l_apercu_et_a_l_envoi(tmp_path, monkeypatch, serie, attendu):
    dossier = _serie(tmp_path / "2024" / "Films.2019", serie, video="Breaking.Bad.2011.S01E01")
    nom_envoye = _envoi(monkeypatch, dossier)
    nom_apercu = _apercu(monkeypatch, tmp_path, dossier)
    assert nom_envoye.startswith(attendu) and nom_apercu.startswith(attendu)


def _bot(content):
    bot = UploadBot.__new__(UploadBot)
    bot.content = content
    bot.cli = SimpleNamespace(scan=None)
    return bot


def _envoi(monkeypatch, dossier: Path, sources: str = "") -> str:
    """Nom que la CLI envoie pour le pack *dossier*."""
    for var in ("U3D_CUSTOM_RELEASE_NAME", "U3D_CUSTOM_NAME_MAP", "U3D_TMDB_ORIGIN"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("U3D_SOURCE_FOLDERS", sources)
    content = _contenu(dossier)
    content._media_file = SimpleNamespace(info="", is_silent=False)
    return _bot(content).normalize_release_name(dossier.name.replace(" ", "."))


def _apercu(monkeypatch, source: Path, dossier: Path) -> str:
    """Nom proposé par la fenêtre de vérification pour le pack *dossier*."""
    from flask import Flask
    from routes import jobs
    monkeypatch.setattr(jobs, "charger_cli", lambda: None)
    monkeypatch.setattr(jobs, "_get_mediainfo", lambda item: (None, False))
    monkeypatch.setattr(jobs, "load_web_config", lambda: {"source_folder": str(source)})
    item = {"id": "1", "name": dossier.name, "type": "season", "season_num": 1,
            "path": str(dossier)}
    with Flask(__name__).test_request_context(json={"items": [item]}):
        return jobs.api_normalize_names().get_json()["items"][0]["normalized"]


def test_la_cli_prend_le_titre_du_dossier_de_serie(tmp_path, monkeypatch):
    dossier = _serie(tmp_path, "Breaking Bad", video="Breaking.Bad.S01E01")
    assert _envoi(monkeypatch, dossier).startswith("Breaking.Bad.S01.")
    assert _envoi(monkeypatch, dossier, str(dossier.parent)).startswith(".S01.")


def test_la_fenetre_prend_le_titre_du_dossier_de_serie(tmp_path, monkeypatch):
    dossier = _serie(tmp_path, "Breaking Bad", video="Breaking.Bad.S01E01")
    assert _apercu(monkeypatch, tmp_path, dossier).startswith("Breaking.Bad.S01.COMPLETE")


# ── Une saison écrite, et une seule ───────────────────────────────────────────

_INTEGRALES = [
    "The.100.INTEGRALE", "Les.4400.INTEGRALE", "Gundam.0083.INTEGRALE", "Show.S01-08.INTEGRALE",
    "Show.S1-10.INTEGRALE", "Show.Saison.1-5.INTEGRALE", "Show.Saison 1 à 5.INTEGRALE",
    "Show.S01.02.03.INTEGRALE", "Show.Saison.1.2.3.INTEGRALE", "Show.Saisons.01.-.10.INTEGRALE",
    "Show.S01E01-E10.INTEGRALE", "Show.Saison.1.au.5.INTEGRALE", "Show.S01\u201305.INTEGRALE",
    "Show.S01~05.INTEGRALE", "Show.Saison 1 a la 5 INTEGRALE", "Show.Saison 1 to 5 INTEGRALE",
    "Show.S01.S05.INTEGRALE", "Show.S01 & 02.INTEGRALE",
]


@pytest.mark.parametrize("marque", _INTEGRALES)
def test_reste_une_integrale(tmp_path, marque):
    nom = f"{marque}.{_QUEUE}"
    assert "iNTEGRALE" in normalize(nom, torrent_pack=True)
    for i in (1, 2):
        _video(tmp_path / nom / f"Show.S01E0{i}.mkv")
    assert _champs(_contenu(tmp_path / nom)) == (0, 0)
    rules = {"integrale": {"enabled": True}, "complete_or_season": {"enabled": True}}
    assert scan_source(str(tmp_path), [], rules)[0][0]["type"] == "integrale"


def test_regle_saison_coupee_l_integrale_garde_son_type(tmp_path):
    _video(tmp_path / f"Show.S01.INTEGRALE.{_QUEUE}" / "Show.S01E01.mkv")
    rules = {"integrale": {"enabled": True}, "complete_or_season": {"enabled": False}}
    assert scan_source(str(tmp_path), [], rules)[0][0]["type"] == "integrale"


def test_saison_a_un_chiffre_au_scan(tmp_path):
    _video(tmp_path / f"Show.S1.INTEGRALE.{_QUEUE}" / "Show.S01E01.mkv")
    rules = {"integrale": {"enabled": True}, "complete_or_season": {"enabled": True}}
    assert scan_source(str(tmp_path), [], rules)[0][0]["type"] == "season"


@pytest.mark.parametrize("nom", ["Season 2006", "The.Fourth.Season.2020", "The.Season.2009",
                                 "Saison 2006"])
def test_une_annee_n_est_pas_une_saison(nom):
    assert not any(t in normalize(f"{nom}.{_QUEUE}") for t in ("S2006", "S2020", "S2009"))


@pytest.mark.parametrize("marque", ["Season.2.E05", "Season.2.Episode.5"])
def test_episode_apres_season_ne_devient_pas_un_pack(marque):
    assert "COMPLETE" not in normalize(f"Show.{marque}.{_QUEUE}", torrent_pack=True)


@pytest.mark.parametrize("nom", ["James.Bond.007.Skyfall", "Apollo.013", "Mission.0083",
                                 "One.Piece.012", "Baki.0x5"])
def test_saison_zero_seulement_si_ecrite(tmp_path, nom):
    from common import title
    from unit3dup.duplicate import CompareTitles
    content = _contenu(_video(tmp_path / f"{nom}.{_QUEUE}.mkv"))
    assert content.category == "movie"
    assert _champs(content) == (None, None)
    compare = CompareTitles.__new__(CompareTitles)
    compare.content_file = title.Guessit(f"{nom}.{_QUEUE}")
    compare.tracker_file = title.Guessit(f"{nom}.720p")
    assert compare.same_season() is True


@pytest.mark.parametrize("marque", ["S00E03", "S0E03", "Saison.0", "Season 0", "S00"])
def test_saison_zero_ecrite(marque):
    from common import title
    assert title.Guessit(f"Show {marque}").guessit_season == 0


# ── Doublons sur le tracker ───────────────────────────────────────────────────

def _distant(nom: str) -> dict:
    from core.saisons import regles
    resolution, tag, saison, episode = regles().lire_nom(nom)
    return {"tracker_id": "1", "name": nom, "resolution": resolution, "type": "", "tag": tag,
            "size_gb": 5.0, "season": saison, "episode": episode, "codec": "h264"}


def test_s01_integrale_en_ligne_reste_un_doublon(tmp_path, monkeypatch):
    from core import duplicate
    _video(tmp_path / f"Show.S01.INTEGRALE.{_QUEUE}" / "Show.S01E01.mkv")
    rules = {"integrale": {"enabled": True}, "complete_or_season": {"enabled": True}}
    item = scan_source(str(tmp_path), [], rules)[0][0]
    item.update(tmdb_id=912345, status="pending")
    distant = _distant("Show.S01.COMPLETE.iNTEGRALE.VFF.1080p.WEB.H264-GRP")
    monkeypatch.setattr(duplicate, "gemini_releases_for_tmdb_id", lambda *a, **k: [distant])
    monkeypatch.setattr(duplicate, "_get_local_size_gb", lambda _: 5.0)
    duplicate._phase4_enrich_releases([item], "GEMINI", 10.0, 1.0, pending_only=False)
    assert item["status"] == "duplicate"


@pytest.mark.parametrize("nom, saison, pack", [
    ("The.Completely.Made.Up.Show.S01E03", 1, False),
    ("Show.S01E03.COMPLETE", 1, False),
    ("Show.S00E03.COMPLETE", 0, False),
    ("Show.S00E01.The.Completely", 0, False),
    ("Show.S00E01.COMPLETE", 0, True),
    ("Show.S01.COMPLETE", 1, True),
])
def test_pack_de_saison_sur_le_tracker(nom, saison, pack):
    from core.saisons import regles
    assert regles().est_pack_de_saison(_distant(f"{nom}.VFF.1080p.WEB-GRP"), saison) is pack
