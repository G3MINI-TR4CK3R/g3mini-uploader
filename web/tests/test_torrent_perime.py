# -*- coding: utf-8 -*-
"""Un .torrent archivé n'est réutilisé que si le dossier n'a pas changé depuis."""
import os
import shutil
import sys
import time
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

WEB = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(WEB), str(WEB.parent)]
os.environ.setdefault("UNIT3DUP_CONFIG_ROOT", __import__("tempfile").mkdtemp())

torf = pytest.importorskip("torf")
from unit3dup.media_manager import common  # noqa: E402
from unit3dup.media_manager.common import UserContent  # noqa: E402

_NOM = "Serie.S01.1080p.WEB.H264-ABC"


def _faire(media: Path, archive: Path) -> None:
    t = torf.Torrent(path=media, trackers=["http://tracker.test/announce"], exclude_globs=["*.torrent"])
    t.generate()
    t.write(archive, overwrite=True)


@pytest.fixture()
def pack(tmp_path):
    dossier = tmp_path / "source" / _NOM
    (dossier / "Subs").mkdir(parents=True)
    for nom in ("S01E01.mkv", "S01E02.mkv", "Subs/é.srt"):
        (dossier / nom).write_bytes(b"a" * 5000)
    archive = tmp_path / f"{_NOM}.torrent"
    time.sleep(0.02)      # horloge des fichiers plus grossière que la nôtre
    _faire(dossier, archive)
    time.sleep(0.02)
    return SimpleNamespace(dossier=dossier, archive=archive, content=SimpleNamespace(
        torrent_path=str(dossier), torrent_name=_NOM))


def _reutilise(pack) -> bool:
    return UserContent._find_existing_torrent_file(pack.content, str(pack.archive)) == str(pack.archive)


def _remplacer_par_un_ancien(dossier):
    autre = dossier.parent / "autre.mkv"
    autre.write_bytes(b"b" * 5000)
    os.utime(autre, (1_000_000_000, 1_000_000_000))
    os.replace(autre, dossier / "S01E02.mkv")


INCHANGE = {
    "rien": lambda d: None,
    "nfo ajouté": lambda d: (d / "info.nfo").write_text("x"),
    "torrent ajouté": lambda d: (d / "x.torrent").write_bytes(b"x"),
}
CHANGE = {
    "épisode ajouté": lambda d: (d / "S01E03.mkv").write_bytes(b"a" * 5000),
    "sous-titre ajouté": lambda d: (d / "Subs" / "en.srt").write_bytes(b"a"),
    "retiré": lambda d: (d / "S01E02.mkv").unlink(),
    "renommé": lambda d: (d / "S01E02.mkv").rename(d / "S01E05.mkv"),
    "taille": lambda d: (d / "S01E02.mkv").write_bytes(b"a" * 5001),
    "même taille": lambda d: (d / "S01E02.mkv").write_bytes(b"b" * 5000),
    "remplacé par un fichier ancien": _remplacer_par_un_ancien,
}


@pytest.mark.parametrize("cas", INCHANGE)
def test_dossier_inchange_torrent_reutilise(pack, cas):
    INCHANGE[cas](pack.dossier)
    assert _reutilise(pack)


@pytest.mark.parametrize("cas", CHANGE)
def test_dossier_modifie_torrent_a_refaire(pack, cas):
    CHANGE[cas](pack.dossier)
    assert not _reutilise(pack)


def test_torrent_range_dans_le_dossier_suit_la_meme_regle(pack):
    range_ = pack.dossier / f"{_NOM}.torrent"
    shutil.move(pack.archive, range_)
    trouve = lambda: UserContent._find_existing_torrent_file(pack.content, str(pack.archive))  # noqa: E731
    assert trouve() == str(range_)
    CHANGE["épisode ajouté"](pack.dossier)
    assert trouve() is None


def test_fichier_seul(tmp_path):
    video, archive = tmp_path / "Film.2024-ABC.mkv", tmp_path / "a.torrent"
    video.write_bytes(b"a" * 5000)
    time.sleep(0.02)
    _faire(video, archive)
    pack = SimpleNamespace(archive=archive, content=SimpleNamespace(torrent_path=str(video), torrent_name=video.name))
    assert _reutilise(pack)
    time.sleep(0.02)
    video.write_bytes(b"b" * 5000)
    assert not _reutilise(pack)


def test_verification_d_un_envoi_ne_juge_que_les_fichiers_listes(pack):
    """Un envoi incertain se vérifie avec le .torrent parti, même si un fichier a été ajouté."""
    CHANGE["épisode ajouté"](pack.dossier)
    assert UserContent._correspond_au_disque(str(pack.archive), pack.content)


def _refaire(pack):
    faux = SimpleNamespace(hash=lambda: None, write=lambda overwrite, full_path: _faire(pack.dossier, pack.archive) or True)
    assert UserContent._calculer(faux, str(pack.archive), True)


def test_envoi_incertain_verifie_avec_le_torrent_parti(pack):
    """Relancer après un ajout récrit l'archive : celle de chaque envoi reste retrouvée."""
    contenus, dates = [], []
    for n in (3, 4, 5):
        contenus.append(pack.archive.read_bytes())
        dates.append(datetime.now().astimezone().isoformat())
        (pack.dossier / f"S01E0{n}.mkv").write_bytes(b"a" * 5000)
        time.sleep(0.02)
        _refaire(pack)
    partis = [UserContent.torrent_parti(str(pack.archive), d) for d in dates]
    assert [Path(p).read_bytes() for p in partis] == contenus and len(set(partis)) == 3
    assert all(UserContent._correspond_au_disque(p, pack.content) for p in partis)
    maintenant = datetime.now().astimezone().isoformat()
    assert UserContent.torrent_parti(str(pack.archive), maintenant) == str(pack.archive)
    assert UserContent.torrent_parti(str(pack.archive), "") == str(pack.archive)
    assert UserContent.torrent_parti("", dates[0]) == ""


def test_mise_de_cote_impossible_l_archive_est_quand_meme_refaite(tmp_path, monkeypatch):
    """Nom si long que la copie ne peut pas exister : la release doit pouvoir partir."""
    video = tmp_path / f"{'a' * 230}.mkv"
    archive = tmp_path / f"{video.name}.torrent"
    video.write_bytes(b"a")
    _faire(video, archive)
    video.write_bytes(b"b" * 5000)
    ecrasements = []
    faux = SimpleNamespace(hash=lambda: None, write=lambda overwrite, full_path: (
        ecrasements.append(overwrite), _faire(video, archive)))
    assert UserContent._calculer(faux, str(archive), True)
    assert ecrasements == [True] and len(list(tmp_path.glob("*.torrent*"))) == 1


def test_date_refusee_par_le_montage(pack, monkeypatch):
    def refuser(*_a, **_k):
        raise PermissionError
    monkeypatch.setattr(common.os, "utime", refuser)
    monkeypatch.setattr(common.os, "chmod", refuser)
    _refaire(pack)
    assert UserContent._patch_torrent_announces(str(pack.archive), [["http://autre.test/announce"]])


def test_annonces_changees_la_date_reste(pack):
    avant = pack.archive.stat().st_mtime_ns
    assert UserContent._patch_torrent_announces(str(pack.archive), [["http://autre.test/announce"]])
    assert pack.archive.stat().st_mtime_ns == avant and b"autre.test" in pack.archive.read_bytes()


def test_fichier_modifie_pendant_le_calcul(pack):
    class Lent:
        def hash(self):
            time.sleep(0.02)
            CHANGE["même taille"](pack.dossier)
            time.sleep(0.02)

        def write(self, overwrite, full_path):
            _faire(pack.dossier, pack.archive)
            return True

    assert UserContent._calculer(Lent(), str(pack.archive), True)
    assert not _reutilise(pack)


def test_torrent_du_tracker_garde_la_date(pack, monkeypatch):
    avant, contenu = pack.archive.stat().st_mtime_ns, pack.archive.read_bytes()

    def telecharger(url, chemin, **_):
        Path(chemin).write_bytes(contenu)
        return True

    monkeypatch.setattr(common, "download_torrent_from_url", telecharger)
    assert UserContent.recuperer_torrent("http://tracker.test/download/1.x", str(pack.archive), api_token=None,
                                         headers=None, comparer=True, tracker_name=None, release_name=_NOM) is None
    assert pack.archive.stat().st_mtime_ns == avant and _reutilise(pack)
