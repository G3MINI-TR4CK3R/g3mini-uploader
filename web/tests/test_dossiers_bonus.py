# -*- coding: utf-8 -*-
"""Dossiers annexes (Bonus, Extras, Sample, Subs…) : ni saison, ni film, ni S01E01.

Les vérifications du CLI tournent dans un sous-processus : importer ``common``
crée le dossier de configuration et fige son emplacement.
"""
import json
import os
import subprocess
import sys
import unicodedata
from pathlib import Path

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import core.scanner as scanner

_ROOT = Path(__file__).resolve().parents[2]

_AUX = [
    "Bonus", "BONUS", "bónus",
    "Extra", "Extras", "Featurette", "featurettes",
    "Making of", "Making.Of", "making-of", "MAKING_OF",
    "Interview", "Interviews", "Trailer", "Trailers",
    "Deleted Scene", "Deleted.Scenes", "Behind the Scene", "Behind-The-Scenes",
    "Sample", "Samples", "Sub", "Subs", "Subtitle", "Subtitles",
    "Sous-titre", "Sous-titres", "sous titres", "SOUS_TITRES",
    unicodedata.normalize("NFC", "Sous-titrés"),
    unicodedata.normalize("NFD", "Sous-titrés"),
]

_NOT_AUX = [
    "Extras.S01.FRENCH.1080p.WEB.H264-GRP",
    "Bonus.Trip.2019.FRENCH.1080p.WEB.H264-GRP",
    "Bonus Trip", "Subway", "CD1", "Show.S01",
]

_FILM = "Film.2020.FRENCH.1080p.WEB.H264-GRP"
_PACK = "Show.S01.FRENCH.1080p.WEB.H264-GRP"
_INTEGRALE = "Serie.INTEGRALE.FRENCH.1080p.WEB.H264-GRP"
_EP = ".FRENCH.1080p.WEB.H264-GRP.mkv"


def _write(base: Path, rel: str, size: int = 1000) -> Path:
    f = base / rel
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_bytes(b"\0" * size)
    return f


def _integrale(base: Path) -> Path:
    for s in (1, 2):
        _write(base, f"{_INTEGRALE}/Serie.S0{s}/Serie.S0{s}E01{_EP}", 5000)
    _write(base, f"{_INTEGRALE}/Bonus/Interview.mkv", 9000)
    _write(base, f"{_INTEGRALE}/Subs/fr.srt")
    return base / _INTEGRALE


def _scan(source: Path, recursive: bool = False) -> dict:
    """Items du scan, indexés par chemin relatif à la source."""
    from core.conf import _web_defaults

    items, err, _ = scanner.scan_source(
        str(source), [], _web_defaults()["rules"], recursive=recursive
    )
    assert err is None
    return {str(Path(i["path"]).relative_to(source)): i for i in items}


@pytest.fixture(autouse=True)
def _no_history(monkeypatch):
    monkeypatch.setattr(scanner, "db_history_paths_set", lambda: set())


@pytest.fixture()
def sorted_scandir(monkeypatch):
    """Ordre de lecture fixe pour que le choix d'un fichier soit reproductible."""
    real = os.scandir
    monkeypatch.setattr(os, "scandir", lambda p=".": iter(sorted(real(p), key=lambda e: e.name)))


# ── Noms reconnus ────────────────────────────────────────────────────────────

@pytest.mark.parametrize("name", _AUX, ids=ascii)
def test_aux_name(name):
    assert scanner.is_aux_dir(name)


@pytest.mark.parametrize("name", _NOT_AUX)
def test_not_aux_name(name):
    assert not scanner.is_aux_dir(name)


# ── Cas 1 : intégrale ────────────────────────────────────────────────────────

def test_integrale_seasons_without_aux_dirs(tmp_path):
    from core.job import Job

    _integrale(tmp_path)
    item = _scan(tmp_path)[_INTEGRALE]
    assert [Path(s).name for s in item["seasons"]] == ["Serie.S01", "Serie.S02"]
    targets = [Path(c[2]).name for c in Job(item, "unit3dup", False)._commands() if c[1] == "-f"]
    assert targets == [_INTEGRALE, "Serie.S01", "Serie.S02"]


# ── Cas 2 : S01E01, le vrai épisode d'abord ──────────────────────────────────

@pytest.mark.parametrize("extract", [
    "Sample/show.s01e01.sample.mkv",
    "Sample/Show.S01E01.mkv",
    "Bonus/Show.S01E01.mkv",
    "Sample.Show.S01E01.mkv",
    "Extrait_Show.S01E01_sample.mkv",
])
def test_s01e01_prefers_real_episode(tmp_path, extract):
    _write(tmp_path, f"{_PACK}/{extract}")
    real = _write(tmp_path, f"{_PACK}/Show.S01E01{_EP}")
    assert scanner.find_s01e01_upload_file(str(tmp_path / _PACK)) == str(real)


@pytest.mark.parametrize("title", ["Short.Stories", "The.Clip", "Extra", "Sample"])
def test_s01e01_title_with_extra_word(tmp_path, title):
    pack = f"{title}.S01.FRENCH.1080p.WEB.H264-GRP"
    _write(tmp_path, f"{pack}/Sample/{title}.S01E01.sample.mkv")
    _write(tmp_path, f"{pack}/{title}.S01E01.sample.mkv")
    real = _write(tmp_path, f"{pack}/{title}.S01E01{_EP}")
    assert scanner.find_s01e01_upload_file(str(tmp_path / pack)) == str(real)


def test_s01e01_extract_when_nothing_else(tmp_path):
    extract = _write(tmp_path, f"{_PACK}/Sample/show.s01e01.sample.mkv")
    assert scanner.find_s01e01_upload_file(str(tmp_path / _PACK)) == str(extract)


def test_s01e01_sibling_episode_beats_local_extract(tmp_path):
    _write(tmp_path, f"{_INTEGRALE}/Sample/serie.s01e01.sample.mkv")
    real = _write(tmp_path, f"Serie.S01.FRENCH-GRP/Serie.S01E01{_EP}")
    found = scanner.find_s01e01_upload_file(str(tmp_path / _INTEGRALE), search_sibling_s01=True)
    assert found == str(real)


@pytest.mark.parametrize("episode_title", ["Short.Circuit", "The.Interview", "Trailer.Park"])
def test_s01e01_local_episode_beats_sibling_release(tmp_path, episode_title):
    release = "Show.INTEGRALE.1080p-A"
    real = _write(tmp_path, f"{release}/Show.S01.1080p-A/Show.S01E01.{episode_title}.1080p-A.mkv")
    _write(tmp_path, "Show.S01.720p-B/Show.S01E01.720p-B.mkv")
    found = scanner.find_s01e01_upload_file(str(tmp_path / release), search_sibling_s01=True)
    assert found == str(real)


def test_preview_s01e01_prefers_real_episode(tmp_path):
    from routes.jobs import _build_sub_items

    pack = tmp_path / "Show.S01.FRENCH-GRP"
    _write(pack, "Sample.Show.S01E01.mkv")
    _write(pack, f"Show.S01E01{_EP}")
    subs = _build_sub_items({"type": "season", "path": str(pack), "name": pack.name})
    assert [s["source_name"] for s in subs] == [Path(f"Show.S01E01{_EP}").stem]


# ── Cas 4 et 5 : ni film ni saison dans le scan ──────────────────────────────

def test_recursive_film_in_cd1(tmp_path):
    film = "Film2.2021.FRENCH.1080p.WEB.H264-GRP"
    _write(tmp_path, f"{film}/CD1/film2.mkv")
    _write(tmp_path, f"{film}/Bonus/Making.of.mkv")
    _write(tmp_path, f"{film}/Subs/fr.srt")
    items = _scan(tmp_path, recursive=True)
    assert items[f"{film}/CD1"]["status"] == "pending"
    assert (items[f"{film}/Bonus"]["type"], items[f"{film}/Bonus"]["status"]) == ("unknown", "skip")
    assert [k for k, i in items.items() if i["status"] == "pending"] == [f"{film}/CD1"]


@pytest.mark.parametrize("recursive", [False, True])
def test_aux_dir_in_source_is_skipped(tmp_path, recursive):
    _write(tmp_path, "Bonus/truc.mkv")
    _write(tmp_path, "Extras/a/b.mkv")
    _write(tmp_path, "Sample/film.mkv")
    items = _scan(tmp_path, recursive=recursive)
    assert sorted(items) == ["Bonus", "Extras", "Sample"]
    assert {(i["type"], i["status"]) for i in items.values()} == {("unknown", "skip")}


@pytest.mark.parametrize("name", [
    "Extras.S01.FRENCH.1080p.WEB.H264-GRP",
    "Bonus.Trip.2019.FRENCH.1080p.WEB.H264-GRP",
])
def test_real_titles_unchanged(tmp_path, name):
    _write(tmp_path, f"{name}/video.mkv")
    assert _scan(tmp_path)[name]["status"] == "pending"


# ── Cas 6 : vidéo analysée par le dashboard ──────────────────────────────────

def test_dashboard_video_outside_aux_dirs(tmp_path):
    from routes.jobs import _find_video_file

    film = _write(tmp_path, f"{_FILM}/{_FILM}.mkv", 2000)
    _write(tmp_path, f"{_FILM}/Bonus/Making.of.mkv", 8000)
    assert _find_video_file({"path": str(tmp_path / _FILM)}) == film


def test_dashboard_video_only_in_aux_dirs(tmp_path):
    from routes.jobs import _find_video_file

    bonus = _write(tmp_path, f"{_FILM}/Bonus/Making.of.mkv")
    assert _find_video_file({"path": str(tmp_path / _FILM)}) == bonus


# ── Cas 3 : vidéo analysée par le CLI, torrent inchangé ──────────────────────

_CLI_SCRIPT = """
import argparse, json, os, sys

# Ordre de parcours fixe : sans cela, le premier fichier dépend du disque.
_walk = os.walk
def _sorted_walk(top, *args, **kwargs):
    for root, dirs, files in _walk(top, *args, **kwargs):
        dirs.sort()
        files.sort()
        yield root, dirs, files
os.walk = _sorted_walk

import torf
import common.utility
from unit3dup.media_manager.ContentManager import ContentManager

data = json.load(sys.stdin)
result = {
    "files": [common.utility.__file__, sys.modules["unit3dup.media_manager.ContentManager"].__file__],
    "names": sorted(common.utility.ManageTitles.AUX_DIR_NAMES),
    "aux": [common.utility.ManageTitles.is_aux_dir(n) for n in data["dirs"]],
    "contents": {},
}
for path in data["paths"]:
    (media,) = ContentManager(path=path, mode="folder", cli=argparse.Namespace(force=None)).process()
    result["contents"][os.path.basename(path)] = {
        "file_name": os.path.relpath(media.file_name, path),
        "meta": sorted("/".join(f["path"]) for f in json.loads(media.metainfo)),
        "size": media.size,
        "doc": sorted(media.doc_description.split("\\n")),
        "torrent": sorted("/".join(f.parts[1:]) for f in torf.Torrent(path=path).files),
    }
print("@@" + json.dumps(result))
"""


@pytest.fixture(scope="module")
def cli(tmp_path_factory):
    base = tmp_path_factory.mktemp("media")
    paths = [_integrale(base)]
    only = "Only.2020.FRENCH.1080p.WEB.H264-GRP"
    _write(base, f"{only}/Bonus/Making.of.mkv")
    paths.append(base / only)
    env = dict(
        os.environ,
        UNIT3DUP_CONFIG_ROOT=str(tmp_path_factory.mktemp("u3d_config_bonus")),
        PYTHONPATH=str(_ROOT),
    )
    proc = subprocess.run(
        [sys.executable, "-c", _CLI_SCRIPT],
        input=json.dumps({"paths": [str(p) for p in paths], "dirs": _AUX + _NOT_AUX}),
        capture_output=True, text=True, cwd=_ROOT, env=env, timeout=120,
    )
    assert proc.returncode == 0, proc.stderr
    result = json.loads(proc.stdout.rsplit("@@", 1)[1])
    assert all(Path(f).resolve().is_relative_to(_ROOT) for f in result["files"])
    return result


def test_cli_and_dashboard_lists_identical(cli):
    assert cli["names"] == sorted(scanner.AUX_DIR_NAMES)
    assert cli["aux"] == [True] * len(_AUX) + [False] * len(_NOT_AUX)


def test_cli_analysed_video_outside_aux_dirs(cli):
    assert cli["contents"][_INTEGRALE]["file_name"] == f"Serie.S01/Serie.S01E01{_EP}"
    assert cli["contents"]["Only.2020.FRENCH.1080p.WEB.H264-GRP"]["file_name"] == "Bonus/Making.of.mkv"


def test_cli_torrent_content_unchanged(cli):
    content = cli["contents"][_INTEGRALE]
    videos = sorted(["Bonus/Interview.mkv"] + [f"Serie.S0{s}/Serie.S0{s}E01{_EP}" for s in (1, 2)])
    assert content["meta"] == content["doc"] == videos
    assert content["size"] == 19000
    assert content["torrent"] == sorted(videos + ["Subs/fr.srt"])
