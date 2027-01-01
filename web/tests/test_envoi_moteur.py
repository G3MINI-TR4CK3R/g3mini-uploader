# -*- coding: utf-8 -*-
"""Tronc du nouveau moteur : .torrent, envoi et résultat de chaque release.

Les échanges complets avec un tracker et un client sont comparés au moteur actuel dans
``test_comparer_moteurs.py`` et ``test_verification.py``.
"""
import _sitebuiltins
import builtins
import os
import sys
import time
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

WEB = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(Path(__file__).parent), str(WEB), str(WEB.parent)]
os.environ.setdefault("UNIT3DUP_CONFIG_ROOT", __import__("tempfile").mkdtemp())

pytest.importorskip("torf")
import requests  # noqa: E402

from common.resultat import ArretUtilisateur, QuestionSansReponse, Resultat  # noqa: E402
from moteur.tronc import envoi, livraison, torrent  # noqa: E402
from moteur.tronc.journal import Journal  # noqa: E402
from moteur.tronc.questions import SansReponse  # noqa: E402
from test_torrent_perime import _NOM, CHANGE, INCHANGE, pack  # noqa: E402, F401

ANNONCES = [["http://tracker.test/announce/pid"]]
LIEN = "http://tracker.test/torrents/download/12.cle"


# ── .torrent ─────────────────────────────────────────────────────────────────

def _preparer(pack, annonces=ANNONCES, **plus):
    torrent.preparer(str(pack.dossier), _NOM, str(pack.archive), annonces, source="Banc", **plus)
    return torrent.lire_info(str(pack.archive))


def _a_cote(pack):
    return sorted(pack.archive.parent.glob(f"{pack.archive.name}.*"))


@pytest.mark.parametrize("cas", [*INCHANGE, *CHANGE])
def test_refait_seulement_si_le_dossier_a_change(pack, cas):
    avant = pack.archive.read_bytes()
    {**INCHANGE, **CHANGE}[cas](pack.dossier)
    time.sleep(0.02)
    info = _preparer(pack)
    assert (b"source" in info) == (cas in CHANGE)       # celui du départ n'a pas de source
    assert [f.read_bytes() for f in _a_cote(pack)] == ([avant] if cas in CHANGE else [])
    assert torrent.correspond_au_disque(str(pack.archive), str(pack.dossier), _NOM)
    assert not torrent.perime(str(pack.archive), str(pack.dossier))


def test_annonces_changees_sans_nouveau_calcul(pack):
    date = pack.archive.stat().st_mtime_ns
    info = _preparer(pack)
    assert b"source" not in info and pack.archive.stat().st_mtime_ns == date
    assert b"announce/pid" in pack.archive.read_bytes() and _a_cote(pack) == []


def test_torrent_range_dans_le_dossier_repris(pack):
    range_ = pack.dossier / f"{_NOM}.torrent"
    os.replace(pack.archive, range_)
    assert b"source" not in _preparer(pack) and range_.is_file()
    assert b"announce/pid" not in range_.read_bytes()       # le sien n'est pas touché


def test_calcul_suivi_prive_et_sans_torrent_dedans(pack):
    (pack.dossier / "vieux.torrent").write_bytes(b"cle")
    pack.archive.unlink()
    vus = []
    info = _preparer(pack, avancer=lambda p: vus.append(p) or "une valeur n'arrête pas le calcul")
    assert info[b"private"] == 1 and info[b"source"] == b"Banc" and vus[-1] == 100
    assert not any(f[b"path"][-1].endswith(b".torrent") for f in info[b"files"])
    assert list(pack.archive.parent.glob("*.part")) == []


def test_fichier_modifie_pendant_le_calcul(pack, monkeypatch):
    pack.archive.unlink()
    calculer = torrent.torf.Torrent.generate

    def generate(t, **plus):
        calculer(t, **plus)
        CHANGE["même taille"](pack.dossier)

    time.sleep(0.02)
    monkeypatch.setattr(torrent.torf.Torrent, "generate", generate)
    _preparer(pack)
    assert torrent.perime(str(pack.archive), str(pack.dossier))


def test_montage_sans_droits_ni_dates(pack, monkeypatch):
    def refuser(*_a, **_k):
        raise PermissionError
    for nom in ("utime", "chmod"):
        monkeypatch.setattr(torrent.os, nom, refuser)
    CHANGE["épisode ajouté"](pack.dossier)
    assert len(_preparer(pack)[b"files"]) == 4


def test_nom_trop_long_pour_une_copie(tmp_path):
    video = tmp_path / f"{'a' * 238}.mkv"
    archive = tmp_path / f"{video.name}.torrent"
    for octets in (b"a", b"b" * 5000):
        video.write_bytes(octets)
        time.sleep(0.02)
        torrent.preparer(str(video), video.name, str(archive), ANNONCES, source="Banc")
    assert torrent.taille(torrent.lire_info(str(archive))) == 5000
    assert list(tmp_path.glob("*.torrent*")) == [archive]


def test_torrent_parti_retrouve(pack):
    contenus, dates = [], []
    for n in (3, 4):
        contenus.append(pack.archive.read_bytes())
        dates.append(datetime.now().astimezone().isoformat())
        (pack.dossier / f"S01E0{n}.mkv").write_bytes(b"a" * 5000)
        time.sleep(0.02)
        _preparer(pack)
    assert [Path(torrent.parti(str(pack.archive), d)).read_bytes() for d in dates] == contenus
    for date in (datetime.now().astimezone().isoformat(), ""):
        assert torrent.parti(str(pack.archive), date) == str(pack.archive)


def test_sans_adresse_ni_pid(pack):
    with pytest.raises(torrent.TorrentImpossible):
        _preparer(pack, annonces=[])


def _telecharger(monkeypatch, octets):
    monkeypatch.setattr(torrent, "download_torrent_from_url",
                        lambda lien, fichier, **_: bool(Path(fichier).write_bytes(octets)))
    monkeypatch.setattr(torrent.time, "sleep", lambda _: None)


def test_le_torrent_du_tracker_remplace_l_archive(pack, monkeypatch):
    date, sien = pack.archive.stat().st_mtime_ns, pack.archive.read_bytes()
    _telecharger(monkeypatch, sien.replace(b"4:infod", b"4:infod7:entropy1:x", 1))
    assert torrent.recuperer(LIEN, str(pack.archive), ANNONCES, cle="", entetes={}) == ""
    octets = pack.archive.read_bytes()
    assert b"entropy" in octets and b"announce/pid" in octets
    assert pack.archive.stat().st_mtime_ns == date


@pytest.mark.parametrize("recu, raison", [(b"<html>", "pas pu être téléchargé"), (None, "ne correspond pas")])
def test_un_autre_torrent_ne_remplace_rien(pack, monkeypatch, recu, raison):
    avant = pack.archive.read_bytes()
    _telecharger(monkeypatch, recu or avant.replace(b"S01E01.mkv", b"S01E09.mkv"))
    assert raison in torrent.recuperer(LIEN, str(pack.archive), ANNONCES, cle="", entetes={})
    assert pack.archive.read_bytes() == avant and list(pack.archive.parent.glob("*.part")) == []


# ── Envoi et résultat ────────────────────────────────────────────────────────

class _Banc:
    """Un tracker réduit à ``repondre``, un client qui dit toujours oui."""

    def __init__(self, pack, monkeypatch):
        self.pack, self.posts, self.ordre = pack, [], []
        self.journal = Journal(pack.archive.with_suffix(".jsonl"))
        self.livreur = livraison.Livreur()
        self.livreur._seed = SimpleNamespace(mettre=lambda *a: (Resultat.EN_SEED, "", "abc"))
        self.reponse = (200, '{"success": true, "data": "%s", "message": "ok"}' % LIEN)
        monkeypatch.setattr(envoi, "trackers_api_data", {"GEMINI": {"url": "http://tracker.test"}})
        monkeypatch.setattr(requests.Session, "send", lambda _session, demande, **_: self._send(demande))
        monkeypatch.setattr(torrent, "recuperer", lambda *a, **k: "")
        monkeypatch.setattr(livraison.time, "sleep", lambda _: None)
        self.recherches = []
        monkeypatch.setattr(livraison.verification, "retrouver", self._retrouver)

    def _send(self, demande):
        self.posts.append(demande)
        self.ordre.append(self.journal.evenements()[-1]["etape"])
        if isinstance(self.reponse, BaseException):
            raise self.reponse
        recue = requests.Response()
        recue.status_code, recue._content = self.reponse[0], self.reponse[1].encode()
        return recue

    def _retrouver(self, parti):
        self.recherches.append(parti)
        raise livraison.verification.Introuvable("introuvable")

    def release(self):
        return self.journal.release(_NOM, str(self.pack.dossier))

    def envoi(self, **champs):
        return envoi.Envoi({"name": _NOM, "anonymous": 0, **champs}, str(self.pack.archive))

    def livrer(self, preparer=None):
        return self.livreur.livrer(self.release(), preparer or self.envoi)

    def fin(self):
        return self.journal.evenements()[-1]


@pytest.fixture()
def banc(pack, monkeypatch):
    return _Banc(pack, monkeypatch)


def test_note_avant_de_partir(banc):
    bilan = banc.livrer()
    assert (bilan.resultat, bilan.empreinte, banc.ordre) == (Resultat.EN_SEED, "abc", ["envoi"])
    assert [e["etape"] for e in banc.journal.evenements()] == ["preparee", "envoi", "en_ligne", "fin"]
    assert banc.fin()["tracker_id"] == "12" and banc.fin()["envoi_parti"] is True


@pytest.mark.parametrize("premiere, partie", [
    ((200, '{"success": true, "data": "%s"}' % LIEN), True), ((500, ""), True),
    (requests.ReadTimeout(), True), ((422, '{"success": false, "data": {"name": ["trop court"]}}'), False),
])
def test_relancee_seulement_si_rien_n_est_parti(banc, premiere, partie):
    banc.reponse = premiere
    banc.livrer()
    banc.reponse = (200, '{"success": true, "data": "%s"}' % LIEN)
    second = banc.livrer()
    assert len(banc.posts) == (1 if partie else 2)
    assert second.resultat is (Resultat.IGNORE if partie else Resultat.EN_SEED)
    assert banc.journal.partie(str(banc.pack.dossier))


def test_relancee_le_premier_resultat_reste_celui_du_dashboard(banc, monkeypatch):
    from core import resultats
    banc.livrer()
    banc.journal = Journal(banc.journal.fichier, run=1)
    assert banc.livrer().resultat is Resultat.IGNORE and len(banc.posts) == 1
    monkeypatch.setattr(resultats, "chemin", lambda *_: banc.journal.fichier)
    lues = resultats.lire("job")
    assert resultats.resultat_du_chemin(str(banc.pack.dossier), lues, {}, [0, 4])[0] == "en_seed"
    assert resultats.bilan(lues)[0] == "en_seed" and resultats.a_envoye(lues)


def test_sans_reponse_une_lecture_jamais_un_second_envoi(banc):
    banc.reponse = requests.ReadTimeout("http://tracker.test/?api_token=SECRET")
    bilan = banc.livrer()
    assert bilan.resultat is Resultat.INCERTAIN and len(banc.posts) == len(banc.recherches) == 1
    assert banc.fin()["a_reverifier"] is True and "SECRET" not in banc.journal.fichier.read_text()


def test_erreur_pendant_la_lecture_de_la_reponse(banc, monkeypatch):
    """Le tracker a répondu, peut-être oui : on va voir, on ne dit pas « rien n'est parti »."""
    monkeypatch.setattr(envoi, "lire", lambda *a: 1 / 0)
    bilan = banc.livrer()
    assert bilan.resultat is Resultat.INCERTAIN and len(banc.recherches) == 1


def test_demande_impossible_a_preparer_pas_notee(banc, monkeypatch):
    monkeypatch.setattr(envoi, "trackers_api_data", {"GEMINI": {"url": "pas une adresse"}})
    bilan = banc.livrer()
    assert bilan.resultat is Resultat.ERREUR and banc.posts == []
    assert [e["etape"] for e in banc.journal.evenements()] == ["preparee", "fin"]


def test_journal_impossible_rien_ne_part(banc, monkeypatch):
    monkeypatch.setattr(banc.journal, "ecrire", lambda *a, **k: False)
    assert banc.livrer().resultat is Resultat.ERREUR and banc.posts == []


@pytest.mark.parametrize("erreur, resultat", [
    (livraison.Arret(Resultat.DOUBLON, "déjà là"), "doublon"), (SansReponse("doublage"), "ignore"),
    (QuestionSansReponse("numéro TMDB"), "ignore"),
    (ValueError("x"), "erreur"), (SystemExit(1), "erreur"),
])
def test_preparation_arretee_la_suivante_continue(banc, erreur, resultat):
    def preparer():
        raise erreur
    banc.livrer(preparer)
    assert (banc.fin()["resultat"], banc.fin()["envoi_parti"], banc.posts) == (resultat, False, [])
    assert banc.livrer().resultat is Resultat.EN_SEED


@pytest.mark.parametrize("ou", ["preparation", "seed"])
def test_exit_ne_ferme_pas_l_entree(banc, monkeypatch, tmp_path, ou):
    """Le vrai ``exit()`` : pytest et le banc ne le montrent pas tout seuls."""
    (tmp_path / "entree").write_text("oui\n")
    sortir = _sitebuiltins.Quitter("exit", "")
    monkeypatch.setattr(builtins, "exit", sortir)
    with open(tmp_path / "entree") as entree:
        monkeypatch.setattr(sys, "stdin", entree)
        if ou == "seed":
            banc.livreur._seed.mettre = lambda *_: exit(1)
            assert banc.livrer().resultat is Resultat.PAS_EN_SEED
        else:
            assert banc.livrer(lambda: exit(1)).resultat is Resultat.ERREUR
        assert entree.readline() == "oui\n" and builtins.exit is sortir


@pytest.mark.parametrize("ou, resultat", [
    ("preparation", Resultat.ERREUR), ("envoi", Resultat.INCERTAIN), ("seed", Resultat.PAS_EN_SEED)])
@pytest.mark.parametrize("arret", [KeyboardInterrupt, ArretUtilisateur])
def test_arret_voulu_le_resultat_est_ecrit_puis_tout_s_arrete(banc, ou, resultat, arret):
    def arreter(*_):
        raise arret()
    if ou == "envoi":
        banc.reponse = arret()
    elif ou == "seed":
        banc.livreur._seed.mettre = arreter
    with pytest.raises(arret):
        banc.livrer(arreter if ou == "preparation" else None)
    assert banc.livreur.bilans[0].resultat is resultat and banc.recherches == []
    assert banc.fin()["resultat"] == resultat.name.lower()


def test_erreur_du_client_apres_l_acceptation(banc):
    banc.livreur._seed.mettre = lambda *a: 1 / 0
    bilan = banc.livrer()
    assert bilan.resultat is Resultat.PAS_EN_SEED and bilan.envoi_parti


def test_429_pendant_une_verification_la_suivante_attend(banc, monkeypatch):
    pauses = []
    monkeypatch.setattr(livraison.time, "sleep", pauses.append)
    def limite(parti):
        banc.recherches.append(parti)
        raise livraison.verification.Introuvable("trop de requêtes", attendre=90)
    monkeypatch.setattr(livraison.verification, "retrouver", limite)
    banc.reponse = (500, "")
    banc.livrer()
    autre = banc.journal.release("B", str(banc.pack.dossier / "S01E01.mkv"))
    bilan = banc.livreur.livrer(autre, banc.envoi)
    assert len(banc.recherches) == len(pauses) == 1 and 80 < bilan.attendre <= 90
    assert "remise à plus tard" in banc.fin()["detail"]
