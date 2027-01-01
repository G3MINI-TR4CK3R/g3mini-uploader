# -*- coding: utf-8 -*-
"""Non-régression de l'envoi : ce que reçoivent le tracker et qBittorrent.

Toutes les valeurs attendues sont écrites en dur et ont été relevées sur la
version d'avant le seed immédiat : ce fichier doit passer sans changement sur
les deux. Un écart veut dire que l'envoi a changé.
"""
import json
import sys
from pathlib import Path

import bencode2
import pytest

sys.path.insert(0, str(Path(__file__).parent))

import faux_services as banc  # noqa: E402

PARTAGE = "/srv/partage"
NFO = "nfo factice — é"
NFO_ENVOYE = b"nfo factice ? \x82"  # converti en CP437

# Champs communs à tous les envois vidéo.
COMMUNS = {
    "description": "description factice", "tmdb": "1", "imdb": "0",
    "tvdb": "0", "mal": "0", "igdb": "0", "anonymous": "0",
    "keywords": "banc", "personal_release": "0",
}


def _formulaire(nom, *videos, **champs):
    """``videos`` : pour un dossier, la CLI en échantillonne une selon l'ordre du disque."""
    mediainfos = tuple(f"mediainfo factice de {video}" for video in videos)
    return {**COMMUNS, "name": nom, "mediainfo": mediainfos, **champs}


FILM = "Amélie.2001.VFF.1080p.BluRay.x264-BANC"
EPISODE = "Série.S02E05.VFF.720p.WEB.H264-BANC"
SAISON = "Série.S01.MULTi.VFF.1080p.WEB.H264-BANC"
INTEGRALE = "Série.Intégrale.VFF.1080p.WEB.H264-BANC"


def _video(chemin, contenu=b"v" * 40000):
    chemin.parent.mkdir(parents=True, exist_ok=True)
    chemin.write_bytes(contenu)


def _nfo(chemin):
    chemin.write_text(NFO, encoding="utf-8")


def _film(medias, config):
    _video(medias / f"{FILM}.mkv")
    _nfo(medias / f"{FILM}.nfo")


def _episode(medias, config):
    _video(medias / EPISODE / f"{EPISODE}.mkv")
    _nfo(medias / EPISODE / f"{EPISODE}.nfo")


def _pack(dossier, fichiers):
    def preparer(medias, config):
        for rang, fichier in enumerate(fichiers):
            _video(medias / dossier / fichier, b"v" * (40000 + rang))
        _nfo(medias / dossier / "release.nfo")
    return preparer


_saison = _pack(SAISON, ["Série.S01E01.mkv", "Série.S01E02.mkv"])
_integrale = _pack(INTEGRALE, ["Saison 1/Série.S01E01.mkv", "Saison 2/Série.S02E01.mkv"])


def _tout(medias, config):
    _film(medias, config)
    _saison(medias, config)


# Envois attendus : (formulaire, nom du .torrent, fichiers, dossier dans « medias »).
# Le formulaire d'un fichier seul n'a pas de liste de fichiers, mais une taille.
ENVOI_FILM = (
    _formulaire("Amelie.2001.VFF.1080p.BluRay.x264-BANC", f"{FILM}.mkv",
                category_id="1", type_id="3", resolution_id="3"),
    f"{FILM}.mkv", 40000, "",
)
ENVOI_EPISODE = (
    _formulaire("Serie.2020.S02E05.VFF.720p.WEB.H264-BANC", f"{EPISODE}.mkv",
                category_id="2", type_id="4", resolution_id="5",
                season_number="2", episode_number="5"),
    f"{EPISODE}.mkv", 40000, EPISODE,
)
ENVOI_SAISON = (
    _formulaire("Serie.2020.S01.COMPLETE.MULTi.VFF.1080p.WEB.H264-BANC",
                "Série.S01E01.mkv", "Série.S01E02.mkv",
                category_id="2", type_id="4", resolution_id="3",
                season_number="1", episode_number="0"),
    SAISON,
    {"Série.S01E01.mkv": 40000, "Série.S01E02.mkv": 40001, "release.nfo": 18},
    "",
)
ENVOI_INTEGRALE = (
    _formulaire("Serie.2020.iNTEGRALE.VFF.1080p.WEB.H264-BANC",
                "Série.S01E01.mkv", "Série.S02E01.mkv",
                category_id="2", type_id="4", resolution_id="3",
                season_number="0", episode_number="0"),
    INTEGRALE,
    {"Saison 1/Série.S01E01.mkv": 40000, "Saison 2/Série.S02E01.mkv": 40001, "release.nfo": 18},
    "",
)

CAS = {
    "film": dict(option="-u", preparer=_film, cible=f"{FILM}.mkv", envois=[ENVOI_FILM]),
    # Comme web/core/job.py : nom seul, depuis le dossier de l'épisode.
    "episode": dict(option="-u", preparer=_episode, cible=f"{EPISODE}.mkv",
                    depuis=EPISODE, envois=[ENVOI_EPISODE]),
    "saison": dict(option="-f", preparer=_saison, cible=SAISON, envois=[ENVOI_SAISON]),
    "integrale": dict(option="-f", preparer=_integrale, cible=INTEGRALE,
                      envois=[ENVOI_INTEGRALE]),
    "scan": dict(option="-scan", preparer=_tout, cible="", envois=[ENVOI_FILM, ENVOI_SAISON]),
}


def _renomme(envoi, **champs):
    return ({**envoi[0], **champs}, *envoi[1:])


OPTIONS = {
    "nom_impose": dict(
        CAS["film"], variables={"U3D_CUSTOM_RELEASE_NAME": "Nom.Choisi.2001.VFF.1080p.BluRay.x264-BANC"},
        envois=[_renomme(ENVOI_FILM, name="Nom.Choisi.2001.VFF.1080p.BluRay.x264-BANC")],
    ),
    "table_de_noms": dict(
        CAS["saison"], variables={"U3D_CUSTOM_NAME_MAP": json.dumps(
            {SAISON: "Saison.Choisie.S01.MULTi.1080p.WEB.H264-BANC"})},
        envois=[_renomme(ENVOI_SAISON, name="Saison.Choisie.S01.MULTi.1080p.WEB.H264-BANC")],
    ),
    "tmdb_impose": dict(
        CAS["film"], variables={"U3D_TMDB_ID": "4242"},
        envois=[_renomme(ENVOI_FILM, tmdb="4242")],
    ),
    "confirme": dict(CAS["film"], options=("-confirm",), saisie="o\n"),
    "multi_tracker": dict(CAS["film"], options=("-mt",)),
}


def _lancer(base, option, preparer, cible, envois, **reste):
    return banc.lancer_cli(base, (), option=option, preparer=preparer, cible=cible,
                           envoi_attendu=bool(envois), **reste)


def _fichiers(info):
    if b"files" not in info:
        return info[b"length"]
    return {"/".join(p.decode() for p in f[b"path"]): f[b"length"] for f in info[b"files"]}


def _verifier(run, envois, partage):
    sortie = run.proc.stdout + run.proc.stderr
    assert run.code == 0, sortie
    assert len(run.tracker.envois) == len(envois), sortie
    recus = {champs["name"]: (champs, joints) for champs, joints in run.tracker.formulaires}
    seeds = {}
    for attendu, nom, fichiers, dossier in envois:
        champs, joints = recus[attendu["name"]]
        assert champs["mediainfo"] in attendu["mediainfo"]
        assert champs == {**attendu, "mediainfo": champs["mediainfo"]}
        assert joints["nfo"] == NFO_ENVOYE
        info = bencode2.bdecode(joints["torrent"])[b"info"]
        assert info[b"name"].decode() == nom
        assert _fichiers(info) == fichiers
        savepath = PARTAGE if partage else str(run.medias / dossier if dossier else run.medias)
        seeds[run.tracker.release(attendu["name"])["hash_tracker"]] = savepath
    assert {h: t["savepath"] for h, t in run.qbit.torrents.items()} == seeds


@pytest.mark.parametrize("partage", [False, True], ids=["local", "partage"])
@pytest.mark.parametrize("cas", list(CAS))
def test_envoi_et_seed_inchanges(tmp_path, cas, partage):
    client = {"SHARED_QBIT_PATH": PARTAGE} if partage else None
    _verifier(_lancer(tmp_path, client=client, **CAS[cas]), CAS[cas]["envois"], partage)


@pytest.mark.parametrize("cas", list(OPTIONS))
def test_options_inchangees(tmp_path, cas):
    _verifier(_lancer(tmp_path, **OPTIONS[cas]), OPTIONS[cas]["envois"], False)


def test_confirmation_refusee_rien_ne_part(tmp_path):
    run = _lancer(tmp_path, **{**CAS["film"], "envois": []}, options=("-confirm",), saisie="n\n")
    assert run.tracker.envois == [] and run.qbit.ajouts == []
