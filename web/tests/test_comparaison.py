"""Règles de doublons : les mêmes cas passés dans les trois contrôles, faux tracker.

Les trois contrôles : recherche TMDB et recherche par nom du dashboard, contrôle de
la CLI avant l'envoi. SIZE_TH = 10 %, seuil « certain » = 0 %.
"""
import argparse
import json
import os
import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(1, os.path.join(os.path.dirname(__file__), "..", ".."))

import pytest
import requests

import core.db as db
import core.duplicate as dup
from core.saisons import regles
from core.scanner import scan_source

_GO = 1024 ** 3
_F = "Film.2020.1080p.WEB.H264"
_S = "Serie.S01.1080p.WEB.H264"
_E = "Serie.S01E05.1080p.WEB.H264"
# Verdicts : les trois contrôles doivent rendre le même
NON, CERTAIN, ASK, PACK = "non", "certain", "peut_etre", "pack"


def _cas(ident, local, go, distant, go_distant, attendu, **attributs):
    return pytest.param(local, go, distant, go_distant, attributs, attendu, id=ident)


def _dossier(nom: str) -> bool:
    """Un pack de saison ou une intégrale : un dossier. « nom/ » en force un."""
    nom = nom.replace(" ", ".").upper()
    return nom.endswith("/") or ".S01-" in nom or ".S01." in nom or ".S02-" in nom or ".S00." in nom or "INTEGRALE" in nom


# ── Vrais doublons : ils doivent rester détectés ─────────────────────────────

VRAIS = [
    _cas("identique", f"{_F}-AAA", 8, f"{_F}-AAA", 8, CERTAIN),
    _cas("meme-team-taille-proche", f"{_F}-AAA", 8, f"{_F}-AAA", 8.4, ASK),
    _cas("meme-team-taille-eloignee", f"{_F}-AAA", 8, f"{_F}-AAA", 12, ASK),
    _cas("autre-team-taille-proche", f"{_F}-AAA", 8, f"{_F}-BBB", 8.4, ASK),
    _cas("autre-team-meme-taille", f"{_F}-AAA", 8, f"{_F}-BBB", 8, ASK),
    _cas("sans-team", "Film.2020.1080p.WEB-DL", 8, "Film.2020.1080p.WEB-DL", 8.3, ASK),
    _cas("2160p", "Film.2020.2160p.WEB.H265-AAA", 15, "Film.2020.2160p.WEB.H265-AAA", 15, CERTAIN),
    _cas("720p", "Film.2020.720p.WEB.H264-AAA", 4, "Film.2020.720p.WEB.H264-AAA", 4, CERTAIN),
    _cas("bluray", "Film.2020.1080p.BluRay.x264-AAA", 10, "Film.2020.1080p.BluRay.x264-AAA", 10, CERTAIN),
    _cas("hdtv", "Film.2020.1080p.HDTV.H264-AAA", 5, "Film.2020.1080p.HDTV.H264-AAA", 5, CERTAIN),
    _cas("codec-inconnu-local", "Film.2020.1080p.WEB-AAA", 8, f"{_F}-AAA", 8, ASK),
    _cas("codec-inconnu-distant", f"{_F}-AAA", 8, "Film.2020.1080p.WEB-AAA", 8, ASK),
    _cas("resolution-inconnue", "Film.2020.WEB.H264-AAA", 8, f"{_F}-AAA", 8, ASK),
    _cas("source-inconnue", "Film.2020.1080p.H264-AAA", 8, f"{_F}-AAA", 8, ASK),
    _cas("x264-h264", "Film.2020.1080p.WEB.x264-AAA", 8, f"{_F}-AAA", 8, CERTAIN),
    _cas("x265-hevc", "Film.2020.1080p.WEB.x265-AAA", 8, "Film.2020.1080p.WEB.HEVC-AAA", 8, CERTAIN),
    _cas("team-casse", f"{_F}-Aaa", 8, f"{_F}-AAA", 12, ASK),
    _cas("accents", "L.Ete.Indien.2020.1080p.WEB.H264-AAA", 8,
         "L.Été.Indien.2020.1080p.WEB.H264-AAA", 8, CERTAIN),
    _cas("meme-nom-codec-inconnu", "Film.2020.1080p.WEB-AAA", 8, "Film 2020 1080p WEB-AAA", 8, CERTAIN),
    _cas("doublage-non-precise", "Film.2020.MULTi.VFI.1080p.WEB.H264-AAA", 8,
         "Film.2020.MULTi.1080p.WEB.H264-AAA", 8, CERTAIN),
    _cas("french-vff", "Film.2020.FRENCH.1080p.WEB.H264-AAA", 8,
         "Film.2020.VFF.1080p.WEB.H264-AAA", 8, CERTAIN),
    _cas("ac3-dd-hdlight", "Film.2020.VFF.1080p.BluRay.HDLight.AC3.5.1.x264-AAA", 8,
         "Film.2020.VFF.1080p.BluRay.DD5.1.x264-AAA", 8, CERTAIN),
    _cas("type-web-noms-bluray", "Film.2020.1080p.BluRay.x264-AAA", 8, "Film.2020.1080p.BluRay.x264-AAA", 8,
         CERTAIN, type="WEB"),
    _cas("dossier-film", f"{_F}-AAA/", 8, f"{_F}-AAA", 8, CERTAIN),
    _cas("categorie-film", f"{_F}-AAA", 8, f"{_F}-AAA", 8, CERTAIN, category_id=1),
    _cas("categorie-en-lettres", f"{_F}-AAA", 8, f"{_F}-AAA", 8, CERTAIN, category="Films"),
    _cas("resolution-du-tracker", f"{_F}-AAA", 8, "Film.2020.WEB.H264-AAA", 8, CERTAIN, resolution="1080p"),
    _cas("type-bdrip", "Film.2020.1080p.BluRay.x264-AAA", 10, "Film.2020.1080p.x264-AAA", 10, ASK,
         type="BDRip"),
    _cas("type-web-dl", f"{_F}-AAA", 8, "Film.2020.1080p.H264-AAA", 8, ASK, type="WEB-DL"),
    _cas("saison", f"{_S}-AAA", 20, f"{_S}-AAA", 20, CERTAIN),
    _cas("saison-meme-team", f"{_S}-AAA", 20, f"{_S}-AAA", 20.6, CERTAIN),
    _cas("saison-autre-team", f"{_S}-AAA", 20, f"{_S}-BBB", 20.6, ASK),
    _cas("saison-categorie", f"{_S}-AAA", 20, f"{_S}-AAA", 20, CERTAIN, category_id=2),
    _cas("saison-animation", f"{_S}-AAA", 20, f"{_S}-AAA", 20, CERTAIN, category_id=6),
    _cas("episode", f"{_E}-AAA", 1, f"{_E}-AAA", 1, CERTAIN),
    _cas("episode-meme-team", f"{_E}-AAA", 1, f"{_E}-AAA", 1.05, CERTAIN),
    _cas("episode-autre-team", f"{_E}-AAA", 1, f"{_E}-BBB", 1.05, ASK),
    _cas("episode-dans-pack", f"{_E}-AAA", 1, f"{_S}-AAA", 20, PACK),
    _cas("episode-dans-pack-complet", f"{_E}-AAA", 1,
         "Serie.S01.COMPLETE.1080p.WEB.H264-BBB", 20, PACK),
    _cas("dossier-episode-dans-pack", f"{_E}-AAA/", 1, f"{_S}-AAA", 20, PACK),
    _cas("dossier-episode", f"{_E}-AAA/", 1, f"{_E}-AAA", 1, CERTAIN),
    _cas("integrale", "Serie.INTEGRALE.1080p.WEB.H264-AAA", 80,
         "Serie.INTEGRALE.1080p.WEB.H264-AAA", 80, CERTAIN),
    _cas("s01-integrale", "Serie.S01.INTEGRALE.1080p.WEB.H264-AAA", 20,
         "Serie.S01.COMPLETE.iNTEGRALE.1080p.WEB.H264-AAA", 20, CERTAIN),
    _cas("speciaux", "Serie.S00.1080p.WEB.H264-AAA", 5,
         "Serie.S00.COMPLETE.1080p.WEB.H264-AAA", 5, CERTAIN),
    # Un nombre lu dans le titre, des numéros du tracker qui contredisent le nom
    _cas("chiffre-dans-le-titre", "Saga.Episode.4.1977.1080p.WEB.H264-AAA", 8,
         "Saga.Episode.4.1977.1080p.WEB.H264-AAA", 8, CERTAIN, category_id=1),
    _cas("plusieurs-saisons", "Serie.S01-S03.1080p.WEB.H264-AAA", 60, "Serie.S01-S03.1080p.WEB.H264-AAA", 60,
         CERTAIN),
    _cas("serie-complete-en-dossier", "Serie.COMPLETE.1080p.WEB.H264-AAA/", 80,
         "Serie.COMPLETE.1080p.WEB.H264-AAA", 80, CERTAIN),
    _cas("episode-numeros-zero", f"{_E}-AAA", 1, f"{_E}-AAA", 1, CERTAIN,
         category_id=2, season_number=0, episode_number=0),
    _cas("saison-numeros-zero", f"{_S}-AAA", 20, f"{_S}-AAA", 20, CERTAIN,
         category_id=2, season_number=0, episode_number=0),
    _cas("double-episode", "Serie.S01E01E02.1080p.WEB.H264-AAA", 2, "Serie.S01E01E02.1080p.WEB.H264-AAA", 2,
         CERTAIN, season_number=1, episode_number=1),
    _cas("nom-avant-numero", f"{_E}-AAA", 1, f"{_E}-AAA", 1, CERTAIN, season_number=1, episode_number=6),
    # Un pack partiel qui contient l'épisode : à confirmer, jamais ignoré d'office
    _cas("episode-dans-pack-partiel", "Serie.S01E05.1080p.WEB.H264-AAA", 1,
         "Serie.S01E01-E05.1080p.WEB.H264-BBB", 5, ASK),
    _cas("episode-dans-double", "Serie.S01E05.1080p.WEB.H264-AAA", 1,
         "Serie.S01E05E06.1080p.WEB.H264-BBB", 2, ASK),
    _cas("double-autre-team", "Serie.S01E01E02.1080p.WEB.H264-AAA", 2,
         "Serie.S01E01E02.1080p.WEB.H264-BBB", 2.08, ASK),
    # Plusieurs saisons : lues de la même façon des deux côtés
    _cas("saisons-meme-team", "Serie.S01-S03.1080p.WEB.H264-AAA", 20,
         "Serie.S01-S03.1080p.WEB.H264-AAA", 20.8, CERTAIN),
    _cas("saisons-autre-team", "Serie.S01-S03.1080p.WEB.H264-AAA", 20,
         "Serie.S01-S03.1080p.WEB.H264-BBB", 20.8, ASK),
    _cas("saisons-deux-ecritures", "Serie.S01-S03.1080p.WEB.H264-AAA", 20,
         "Serie.S01.S02.S03.1080p.WEB.H264-AAA", 20, CERTAIN),
    _cas("vostfr-multi-subs", "Film.2020.VOSTFR.1080p.WEB.H264-AAA", 8,
         "Film.2020.VOSTFR.Multi-Subs.1080p.WEB.H264-AAA", 8, ASK),
    _cas("french-dans-le-titre", "Serie.S01E04.The.French.Connection.VOSTFR.1080p.WEB.H264-AAA", 1,
         "Serie.S01E04.VOSTFR.1080p.WEB.H264-AAA", 1, CERTAIN),
    _cas("french-dans-le-titre-pack", "Serie.S01E04.French.Kiss.VOSTFR.1080p.WEB.H264-AAA", 1,
         "Serie.S01.VOSTFR.1080p.WEB.H264-AAA", 20, PACK),
    _cas("french-titre-de-serie", "The.French.Village.S01.VOSTFR.1080p.WEB.H264-AAA", 20,
         "The.French.Village.S01.VOSTFR.1080p.WEB.H264-BBB", 20.6, ASK),
    _cas("special", "Serie.S00E03.1080p.WEB.H264-AAA", 1, "Serie.S00E03.1080p.WEB.H264-AAA", 1, CERTAIN),
]


# ── Ce qui n'est pas un doublon, ou pas un doublon sûr ───────────────────────

AUTRES = [
    # Contrôles à garder : codec, résolution, source
    _cas("h264-h265", f"{_F}-AAA", 8, "Film.2020.1080p.WEB.H265-AAA", 8, NON),
    _cas("h265-av1", "Film.2020.1080p.WEB.H265-AAA", 8, "Film.2020.1080p.WEB.AV1-AAA", 8, NON),
    _cas("saison-codec", f"{_S}-AAA", 20, "Serie.S01.1080p.WEB.x265-AAA", 20, NON),
    _cas("resolution", f"{_F}-AAA", 8, "Film.2020.2160p.WEB.H264-AAA", 8.4, NON),
    _cas("source", f"{_F}-AAA", 8, "Film.2020.1080p.BluRay.x264-AAA", 8, NON),
    _cas("source-resolution-codec", "Film.2020.1080p.WEB.x265-AAA", 8,
         "Film.2020.2160p.BluRay.x264-BBB", 8.4, NON),
    _cas("source-du-tracker", "Film.2020.1080p.WEB-AAA", 8, "Film.2020.1080p-AAA", 8, NON, type="BDRip"),
    _cas("autre-team-taille-eloignee", f"{_F}-AAA", 8, f"{_F}-BBB", 12, NON),
    # Cause 10 : sans TEAM, rien ne compense un écart de taille
    _cas("web-dl-pas-une-team", "Film.2020.1080p.WEB-DL", 8, "Film.2020.1080p.WEB-DL", 12, NON),
    _cas("saison-web-dl", "Serie.S01.1080p.WEB-DL", 20, "Serie.S01.1080p.WEB-DL", 5, NON),
    _cas("blu-ray-pas-une-team", "Film.2020.1080p.Blu-Ray", 8, "Film.2020.1080p.Blu-Ray", 12, NON),
    _cas("he-aac-pas-une-team", "Film.2020.1080p.WEB.HE-AAC", 8, "Film.2020.1080p.WEB.HE-AAC", 12, NON),
    _cas("notag", f"{_F}-NoTAG", 8, f"{_F}-NoTAG", 12, NON),
    # VOSTFR face à un doublage français
    _cas("vostfr-multi", "Film.2020.VOSTFR.1080p.WEB.H264-AAA", 8, "Film.2020.MULTi.1080p.WEB.H264-AAA", 8, NON),
    _cas("vff-vostfr", "Film.2020.VFF.1080p.WEB.H264-AAA", 8, "Film.2020.VOSTFR.1080p.WEB.H264-AAA", 8, NON),
    _cas("saison-vostfr", "Serie.S01.VOSTFR.1080p.WEB.H264-AAA", 20, "Serie.S01.VFF.1080p.WEB.H264-AAA", 20, NON),
    _cas("pack-autre-langue", "Serie.S01E05.VOSTFR.1080p.WEB.H264-AAA", 1,
         "Serie.S01.VFF.1080p.WEB.H264-AAA", 20, NON),
    # Cause 7 : film et série
    _cas("film-contre-serie", f"{_F}-AAA", 1, "Film.S03E02.1080p.WEB.H264-AAA", 1, NON, category_id=2),
    _cas("film-categorie-serie", f"{_F}-AAA", 8, f"{_F}-AAA", 8.4, NON, category="TV"),
    _cas("serie-categorie-film", f"{_E}-AAA", 1, f"{_E}-AAA", 1.05, NON, category_id=1),
    _cas("film-numerote-sans-categorie", f"{_F}-AAA", 1, "Film.S03E02.1080p.WEB.H264-AAA", 1, ASK),
    _cas("saison-du-tracker", f"{_F}-AAA", 1, f"{_F}-AAA", 1.05, ASK, season_number=3, episode_number=2),
    # Saisons et épisodes
    _cas("autre-saison", f"{_S}-AAA", 20, "Serie.S02.1080p.WEB.H264-AAA", 20, NON),
    _cas("autre-episode", f"{_E}-AAA", 1, "Serie.S01E06.1080p.WEB.H264-AAA", 1, NON),
    _cas("episode-autre-pack", f"{_E}-AAA", 1, "Serie.S02.1080p.WEB.H264-AAA", 20, NON),
    _cas("pack-autre-resolution", f"{_E}-AAA", 1, "Serie.S01.2160p.WEB.H264-AAA", 40, NON),
    _cas("dossier-episode-autre", f"{_E}-AAA/", 1, "Serie.S01E06.1080p.WEB.H264-AAA", 1, NON),
    _cas("saison-contre-episode", f"{_S}-AAA", 20, f"{_E}-AAA", 20, NON),
    _cas("saison-contre-integrale", f"{_S}-AAA", 20, "Serie.INTEGRALE.1080p.WEB.H264-AAA", 80, NON),
    _cas("numero-du-tracker", f"{_E}-AAA", 1, "Serie.1080p.WEB.H264-AAA", 1, NON,
         season_number=1, episode_number=6),
    # Faux pack : le numéro 0 du tracker n'efface pas l'épisode écrit dans le nom
    _cas("episode-numero-zero", f"{_E}-AAA", 1, "Serie.S01E01.1080p.WEB.H264-AAA", 1, NON,
         season_number=1, episode_number=0),
    _cas("hors-du-pack-partiel", "Serie.S01E08.1080p.WEB.H264-AAA", 1,
         "Serie.S01E01-E05.1080p.WEB.H264-AAA", 5, NON, season_number=1, episode_number=0),
    _cas("saisons-plus-longues", "Serie.S01-S03.1080p.WEB.H264-AAA", 20,
         "Serie.S01-S04.1080p.WEB.H264-AAA", 20, NON),
    _cas("saisons-decalees", "Serie.S01-S03.1080p.WEB.H264-AAA", 20,
         "Serie.S02-S03.1080p.WEB.H264-AAA", 20, NON),
    # Une résolution n'est pas une TEAM
    _cas("bluray-1080p", "Film (2020) Bluray-1080p", 8, "Film (2020) Bluray-1080p", 14, NON),
    _cas("webdl-1080p", "Film (2020) WEBDL-1080p", 8, "Film (2020) WEBDL-1080p", 14, NON),
]


# ── Langue : même verdict pour un film, une saison, un épisode, dans les deux sens ──

_IDENT = CERTAIN    # même langue : même TEAM et même taille, donc certain
_LANGUES = [
    ("VFF", "VFQ", NON), ("MULTi.VFF", "MULTi.VFQ", NON), ("VFF", "MULTi.VFQ", NON), ("TRUEFRENCH", "VFQ", NON),
    ("VOSTFR", "VFF", NON), ("VOSTFR", "VFQ", NON), ("VOSTFR", "MULTi", NON), ("SUBFRENCH", "FRENCH", NON),
    ("VOSTFR", "MULTi.VF2", NON), ("VO", "VFF", NON), ("ENGLISH", "VFF", NON), ("VO", "MULTi", NON),
    ("VFF", "VF2", ASK), ("VFF", "VFF.VFQ", ASK), ("VFF", "MULTi.VFF", ASK), ("VOF", "VFF", ASK),
    ("", "VFF", ASK), ("", "MULTi", ASK), ("", "VOSTFR", ASK), ("", "VO", ASK),
    ("MULTi", "MULTi.VFQ", ASK), ("FRENCH", "VFQ", ASK), ("VF", "VFQ", ASK), ("MULTi", "FRENCH", ASK),
    ("VFI", "VFQ", ASK), ("VOSTFR", "VO", ASK), ("FRENCH.VOSTFR", "VFF", ASK), ("FRENCH.VOSTFR", "VOSTFR", ASK),
    ("MULTi", "MULTi.VFF", _IDENT), ("FRENCH", "VFF", _IDENT), ("VFI", "VFF", _IDENT), ("VF", "VFF", _IDENT),
    ("TRUEFRENCH", "VFF", _IDENT), ("VOSTFR", "SUBFRENCH", _IDENT), ("VF2", "VFF.VFQ", _IDENT),
    ("FRENCH.VFQ", "VFQ", _IDENT), ("MULTi.VFi.VFQ", "MULTi.VF2", _IDENT), ("", "", _IDENT),
    ("VFF.VOSTFR", "VFF", _IDENT),
]


def _cas_langue():
    for contenu, go in (("Film.2020", 8), ("Serie.S01", 20), ("Serie.S01E05", 1)):
        def nom(langue):
            return ".".join(filter(None, (contenu, langue, "1080p.WEB.H264-AAA")))
        for a, b, attendu in _LANGUES:
            for ici, la in dict.fromkeys([(a, b), (b, a)]):
                yield _cas(f"{contenu}-{ici or 'rien'}-{la or 'rien'}", nom(ici), go, nom(la), go, attendu)


_T = "1080p.WEB.H264-AAA"
LANGUE = list(_cas_langue()) + [
    _cas("saison-vfq-vff-3pct", f"Serie.S01.VFQ.{_T}", 20, f"Serie.S01.VFF.{_T}", 20.6, NON),
    _cas("saison-multi-multi-vff-3pct", f"Serie.S01.MULTi.{_T}", 20, f"Serie.S01.MULTi.VFF.{_T}", 20.6, CERTAIN),
    _cas("film-french-vff-3pct", f"Film.2020.FRENCH.{_T}", 8, f"Film.2020.VFF.{_T}", 8.3, ASK),
    _cas("langue-inconnue-autre-team-eloignee", f"Serie.S01.VFF.{_T}", 20, "Serie.S01.1080p.WEB.H264-BBB", 30, NON),
    # Un titre n'est pas une langue ; la partie technique, si
    _cas("titre-french-exit", f"French.Exit.2020.VOSTFR.{_T}", 8, f"French.Exit.2020.VFF.{_T}", 8, NON),
    _cas("titre-french-exit-sans-langue", f"French.Exit.2020.{_T}", 8, f"French.Exit.2020.VFQ.{_T}", 8, ASK),
    _cas("titre-the-french", f"The.French.Village.S01.{_T}", 20, f"The.French.Village.S01.VFQ.{_T}", 20, ASK),
    _cas("episode-finit-par-french", f"Serie.S01E05.Learning.French.{_T}", 1, f"Serie.S01E05.{_T}", 1, CERTAIN),
    _cas("episode-french-kiss", f"Serie.S01E05.French.Kiss.{_T}", 1, f"Serie.S01E05.VOSTFR.{_T}", 1, ASK),
    _cas("episode-titre-et-langue", f"Serie.S01E05.Le.Titre.FRENCH.{_T}", 1, f"Serie.S01E05.VOSTFR.{_T}", 1, NON),
    _cas("langue-avant-annee", f"Serie.S01.VOSTFR.2021.{_T}", 20, f"Serie.S01.VFF.2021.{_T}", 20, NON),
    _cas("french-avant-annee", f"Serie.S01.FRENCH.2021.{_T}", 20, f"Serie.S01.VOSTFR.2021.{_T}", 20, NON),
    _cas("annee-avant-saison", f"Serie.2021.S01.VFQ.{_T}", 20, f"Serie.S01.VFF.{_T}", 20.6, NON),
    _cas("langue-apres-technique", "Serie.S01.1080p.WEB.H264.VFQ-AAA", 20, f"Serie.S01.VFF.{_T}", 20.6, NON),
    _cas("langue-avant-saison", f"Serie.VFF.S01.{_T}", 20, f"Serie.VFQ.S01.{_T}", 20.6, NON),
    _cas("film-langue-avant-annee", f"Film.VFQ.2020.{_T}", 8, f"Film.2020.VFQ.{_T}", 8, CERTAIN),
]


# Langue ou mot du titre à côté de VOSTFR : jamais un vrai doublon perdu, ni un épisode ignoré
_DOUTEUX = [
    ("Serie.S01.Multi.VOSTFR", "Serie.S01.MULTi.VFF", CERTAIN),
    ("Serie.Multi.VOSTFR.S01", "Serie.S01.MULTi.VFF", CERTAIN),
    ("Le.Film.Multi.VOSTFR.2020", "Le.Film.2020.MULTi", CERTAIN),
    ("SERIE.S01E05.LE.TITRE.VF.VOSTFR", "Serie.S01E05.VFF", ASK),
    ("SERIE.S01E05.LE.TITRE.FRENCH.VOSTFR", "Serie.S01E05.FRENCH", ASK),
    ("SERIE.S01E05.LE.TITRE.VF.SUBFRENCH", "Serie.S01E05.VFF", ASK),
    ("Serie.S01.French.Vostfr", "Serie.S01.VFF", ASK),
    ("Le.Film.FRENCH.VOSTFR.2020", "Le.Film.2020.VFF", ASK),
    ("Le.Film.VF.VOSTFR.2020", "Le.Film.2020.VFF", ASK),
    ("Serie.VF.VOSTFR.S01", "Serie.S01.VFF", ASK),
    ("Serie.S01.Multi.AAC.VOSTFR", "Serie.S01.MULTi.VFF", ASK),
    ("Serie.S01.Multi.Audio.VOSTFR", "Serie.S01.MULTi.VFF", ASK),
    ("Serie.S01.Multi.Langues.VOSTFR", "Serie.S01.MULTi.VFF", ASK),
    ("Serie.S01E05.Multi.AD.VOSTFR", "Serie.S01E05.MULTi.VFF", ASK),
    ("Le.Film.Multi.AAC.VOSTFR.2020", "Le.Film.2020.MULTi", ASK),
    ("LE.FILM.S01E05.VF.ET.VOSTFR", "Le.Film.S01E05.VFF", ASK),
    ("Serie.S01E05.Broken.In.ENGLISH", "Serie.S01E05.VFF", ASK),
]


def _cas_douteux():
    for a, b, attendu in _DOUTEUX:
        go = 8 if "Film" in a else 1 if "E05" in a else 20
        for ecriture in dict.fromkeys((a, a.lower(), a.replace(".", " "))):
            x, y = f"{ecriture}.{_T}", f"{b}.{_T}"
            for ici, la in ((x, y), (y, x)):
                if " " in ici and go == 20:
                    ici += "/"      # une saison : un dossier
                yield _cas(f"{ici}-{la}", ici, go, la, go, attendu)


DOUTEUX = list(_cas_douteux()) + [
    _cas("multi-vostfr-pack-multi", f"Serie.S01E05.Multi.VOSTFR.{_T}", 1, f"Serie.S01.MULTi.VOSTFR.{_T}", 20, PACK),
    _cas("multi-vostfr-pack-vostfr", f"Serie.S01E05.Multi.VOSTFR.{_T}", 1, f"Serie.S01.VOSTFR.{_T}", 20, NON),
    _cas("multi-nf-vostfr-pack", f"Serie.S01E05.Multi.NF.VOSTFR.{_T}", 1, f"Serie.S01.VOSTFR.{_T}", 20, ASK),
    _cas("titre-vf-vostfr-pack", f"SERIE.S01E05.LE.TITRE.VF.VOSTFR.{_T}", 1, f"Serie.S01.VOSTFR.{_T}", 20, ASK),
]


# ── Pack et source ───────────────────────────────────────────────────────────

_E6 = "Serie.S01E06"
PACKS = [
    _cas("pack-meme-langue", f"{_E6}.MULTi.VFF.{_T}", 1, f"Serie.S01.MULTi.VFF.{_T}", 20, PACK),
    _cas("pack-langue-equivalente", f"{_E6}.MULTi.{_T}", 1, f"Serie.S01.MULTi.VFF.{_T}", 20, PACK),
    *(_cas(f"episode-{partie}", f"{_E6}.{_T}", 1, f"Serie.S01.{partie}.{_T}", 10, ASK)
      for partie in ("Part1", "Part.1", "Vol.1", "Volume.1", "Partie.1", "Pt.1", "INCOMPLETE")),
    _cas("pack-vfq-vff", f"{_E6}.VFQ.{_T}", 1, f"Serie.S01.VFF.{_T}", 20, NON),
    _cas("pack-vff-vfq", f"{_E6}.VFF.{_T}", 1, f"Serie.S01.VFQ.{_T}", 20, NON),
    _cas("pack-partiel-vfq-vff", f"{_E6}.VFQ.{_T}", 1, f"Serie.S01E01-E08.VFF.{_T}", 9, NON),
    _cas("pack-part-vfq-vff", f"{_E6}.VFQ.{_T}", 1, f"Serie.S01.Part1.VFF.{_T}", 9, NON),
    *(_cas(f"pack-vff-{langue or 'rien'}", f"{_E6}.VFF.{_T}", 1,
           f"Serie.S01.{langue}.{_T}".replace("..", "."), 20, ASK) for langue in ("MULTi.VFF", "VF2", "")),
    _cas("pack-sans-resolution", f"{_E6}.{_T}", 1, "Serie.S01.WEB.H264-AAA", 20, ASK),
    _cas("pack-sans-codec", f"{_E6}.{_T}", 1, "Serie.S01.1080p.WEB-AAA", 20, ASK),
    _cas("pack-sans-source", f"{_E6}.{_T}", 1, "Serie.S01.1080p.H264-AAA", 20, ASK),
    _cas("pack-source-du-tracker", f"{_E6}.{_T}", 1, "Serie.S01.1080p.H264-AAA", 20, PACK, type="WEB-DL"),
    _cas("part1-part2", f"Serie.S01.Part1.{_T}", 10, f"Serie.S01.Part2.{_T}", 10, NON),
    _cas("vol1-vol2", f"Serie.S01.Vol.1.{_T}", 10, f"Serie.S01.Vol.2.{_T}", 10, NON),
    _cas("partie1-partie2", f"Serie.S01.Partie.1.{_T}", 10, f"Serie.S01.Partie.2.{_T}", 10, NON),
    _cas("saison-part1", f"Serie.S01.{_T}", 20, f"Serie.S01.Part1.{_T}", 20, NON),
    _cas("part1-saison", f"Serie.S01.Part1.{_T}", 20, f"Serie.S01.{_T}", 20, NON),
    _cas("part2-partie-2", f"Serie.S01.Part2.{_T}", 10, f"Serie.S01.Partie.2.{_T}", 10, CERTAIN),
    _cas("saison-incomplete", f"Serie.S01.{_T}", 20, f"Serie.S01.INCOMPLETE.{_T}", 20, ASK),
    _cas("saison-deux-parties", f"Serie.S01.{_T}", 20, f"Serie.S01.Part.1-2.{_T}", 20, ASK),
    _cas("titre-episode-part-2", f"Serie.S01E05.Part.2.{_T}", 1, f"Serie.S01E05.{_T}", 1, CERTAIN),
    _cas("titre-episode-part-2-pack", f"Serie.S01E05.Part.2.{_T}", 1, f"Serie.S01.{_T}", 20, PACK),
    _cas("saison-complete", f"Serie.S01.COMPLETE.{_T}", 20, f"Serie.S01.{_T}", 20, CERTAIN),
    # Source d'un 2160p, et source que guessit perd
    _cas("uhd-web", "Serie.S01.2160p.WEB.H265-AAA", 60, "Serie.S01.2160p.UHD.BluRay.x265-AAA", 61, NON),
    _cas("uhd-pack", "Serie.S01E06.2160p.WEB.H265-AAA", 3, "Serie.S01.2160p.BluRay.x265-AAA", 60, NON),
    _cas("uhd-pack-meme-source", "Serie.S01E06.2160p.BluRay.x265-AAA", 3, "Serie.S01.2160p.UHD.BluRay.x265-AAA", 60,
         PACK),
    _cas("web-hdr", "Serie.S01E06.2160p.WEB.HDR.H265-AAA", 3, "Serie.S01.2160p.WEB.HDR.H265-AAA", 60, PACK),
    _cas("web-hdr-bluray", "Serie.S01.2160p.WEB.HDR.H265-AAA", 60, "Serie.S01.2160p.HDR.BluRay.x265-AAA", 60, NON),
    _cas("web-hdlight", "Serie.S01E06.1080p.WEB.HDLight.x264-AAA", 1, "Serie.S01.1080p.BluRay.x264-AAA", 20, NON),
]


# ── Édition, image, source, correction ───────────────────────────────────────

_B = "1080p.BluRay.x264-AAA"
_U = "WEB.H265-AAA"
# (fin du nom, fin du nom, verdict) : film, saison et épisode, dans les deux sens, même taille
_VERSIONS = [
    # Édition
    *((f"{a}.{_B}", f"{b}.{_B}".lstrip("."), attendu) for a, b, attendu in (
        ("Extended.Cut", "Extended", _IDENT), ("Extended.Edition", "Extended", _IDENT),
        ("Version.Longue", "Extended", _IDENT), ("Directors.Cut", "Director's.Cut", _IDENT),
        ("DC", "Directors.Cut", _IDENT), ("Theatrical", "", _IDENT), ("Theatrical.Cut", "", _IDENT),
        ("Extended", "", ASK), ("Version.Longue", "", ASK), ("Final.Cut", "", ASK), ("IMAX", "", ASK), ("3D", "", ASK),
        ("Unrated", "", ASK), ("Extended", "Directors.Cut", NON), ("Unrated", "Extended", NON),
        ("Extended", "Theatrical", NON), ("Unrated.Extended", "Extended", ASK), ("Uncut", "Unrated", ASK),
        ("Remastered", "", ASK), ("Criterion", "", ASK), ("Extended.Remastered", "Extended", ASK),
        ("4K.Remastered", "4K.Remastered", _IDENT))),
    (f"Extended.{_B}", "BluRay.x264-AAA", ASK), (f"Extended.{_B}", "1080p.x264-AAA", ASK),
    (f"Theatrical.{_B}", "Extended.BluRay.x264-AAA", NON),
    # Image
    *((f"2160p.{a}.{_U}", f"2160p.{b}.{_U}".replace("..", "."), attendu) for a, b, attendu in (
        ("HDR", "SDR", NON), ("DV", "SDR", NON), ("DV", "HDR", NON), ("DV", "HDR10+", NON),
        ("HDR", "", ASK), ("DV.HDR", "", ASK), ("HDR10", "HDR", _IDENT), ("DV", "DoVi", _IDENT),
        ("Dolby.Vision", "DV", _IDENT), ("HDR10+", "HDR10Plus", _IDENT), ("DV.HDR", "HDR.DV", _IDENT),
        ("DV.HDR", "HDR", ASK), ("DV.HDR", "DV", ASK), ("HDR10+", "HDR", ASK), ("HDR10+", "HDR10", ASK))),
    (f"2160p.HDR.{_U}", "WEB.H265-AAA", ASK), (f"2160p.HDR.{_U}", "2160p.H265-AAA", ASK),
    (f"1080p.HDR.{_U}", f"1080p.{_U}", ASK), (f"1080p.DV.{_U}", f"1080p.{_U}", ASK),
    ("4KLight.x265-AAA", "2160p.BluRay.x265-AAA", _IDENT), ("4KLight.x265-AAA", "1080p.BluRay.x265-AAA", NON),
    ("4KLight.x265-AAA", "2160p.4KLight.x265-AAA", _IDENT),
    # Source
    ("1080p.BluRay.x264-AAA", "1080p.BluRay.REMUX.AVC-AAA", NON), (_B, "1080p.REMUX.AVC-AAA", NON),
    (_B, "1080p.BDREMUX.AVC-AAA", NON), ("1080p.BDREMUX.AVC-AAA", "1080p.BluRay.REMUX.AVC-AAA", _IDENT),
    ("1080p.BluRay.AVC-AAA", "1080p.BluRay.REMUX.AVC-AAA", ASK), (_B, "1080p.BluRay.ISO.AVC-AAA", NON),
    ("1080p.BluRay.REMUX.AVC-AAA", "1080p.BluRay.ISO.AVC-AAA", NON),
    ("1080p.WEB-DL.H264-AAA", "1080p.WEB.H264-AAA", _IDENT),
    ("1080p.WEBRip.H264-AAA", "1080p.WEB.H264-AAA", ASK), ("1080p.WEBRip.H264-AAA", "1080p.WEB-DL.H264-AAA", ASK),
    ("1080p.HDLight.x264-AAA", _B, _IDENT), ("1080p.BluRay.HDLight.x264-AAA", _B, _IDENT),
    ("1080p.HDLight.x264-AAA", "1080p.WEB.x264-AAA", ASK),
    ("4KLight.x265-AAA", "2160p.WEB.x265-AAA", ASK), ("1080p.BluRay.HDLight.x264-AAA", "1080p.WEB.x264-AAA", NON), ("1080p.mHD.x264-AAA", _B, _IDENT),
    ("1080p.WEB.HDLight.x264-AAA", "1080p.WEB.x264-AAA", _IDENT),
    # Correction
    *((f"{a}.{_T}", f"{b}.{_T}".lstrip("."), attendu) for a, b, attendu in (
        ("REPACK", "", ASK), ("PROPER", "", ASK), ("RERIP", "", ASK), ("REPACK2", "REPACK", ASK),
        ("PROPER", "REPACK", ASK), ("PROPER", "PROPER", _IDENT))),
    ("1080p.WEB.H264.REPACK-AAA", f"REPACK.{_T}", _IDENT),
]


def _cas_versions():
    for contenu, go in (("Film.2020", 8), ("Serie.S01", 20), ("Serie.S01E05", 1)):
        for a, b, attendu in _VERSIONS:
            for ici, la in dict.fromkeys([(a, b), (b, a)]):
                yield _cas(f"{contenu}-{ici}-{la}", f"{contenu}.{ici}", go, f"{contenu}.{la}", go, attendu)


_H = "2160p.HDR.WEB.H265"
_SDR = "2160p.WEB.H265"
VERSIONS = list(_cas_versions()) + [
    # HDR écrit d'un seul côté : la même TEAM à 1 % près a pu l'oublier, sinon une autre version
    _cas("film-hdr-3pct", f"Film.2020.{_H}-AAA", 15, f"Film.2020.{_SDR}-AAA", 15.5, NON),
    _cas("film-hdr-autre-team", f"Film.2020.{_H}-AAA", 15, f"Film.2020.{_SDR}-BBB", 15, NON),
    _cas("saison-hdr-3pct", f"Serie.S01.{_SDR}-AAA", 60, f"Serie.S01.{_H}-AAA", 62, NON),
    _cas("pack-hdr", f"{_E6}.{_H}-AAA", 3, f"Serie.S01.{_SDR}-AAA", 60, ASK),
    _cas("pack-hdr-autre-team", f"{_E6}.{_H}-AAA", 3, f"Serie.S01.{_SDR}-BBB", 60, NON),
    _cas("pack-hdr-sdr", f"{_E6}.{_H}-AAA", 3, "Serie.S01.2160p.SDR.WEB.H265-AAA", 60, NON),
    _cas("pack-dv-hdr", f"{_E6}.2160p.DV.HDR.WEB.H265-AAA", 3, f"Serie.S01.{_H}-AAA", 60, ASK),
    # Une version même un peu plus grosse reste la même
    _cas("saison-extended-3pct", f"Serie.S01.Extended.{_T}", 20, f"Serie.S01.{_T}", 20.6, NON),
    _cas("saison-repack-3pct", f"Serie.S01.REPACK.{_T}", 20, f"Serie.S01.{_T}", 20.6, ASK),
    _cas("film-remux-3pct", f"Film.2020.{_B}", 8, "Film.2020.1080p.BluRay.REMUX.AVC-AAA", 8.3, NON),
    # Packs
    *(_cas(f"pack-{a}-{b}", f"{_E6}.{a}.{_T}".replace("..", "."), 1, f"Serie.S01.{b}.{_T}".replace("..", "."), 20, attendu)
      for a, b, attendu in (("REPACK", "", ASK), ("", "REPACK", ASK), ("REPACK", "REPACK", PACK), ("PROPER", "", ASK),
                            ("Extended", "", ASK), ("", "Extended", ASK), ("Extended", "Unrated", NON), ("", "HDR", ASK),
                            ("Remastered", "", ASK),
                            ("Theatrical", "", PACK), ("Le.Titre.REPACK", "", ASK))),
    _cas("pack-webrip", f"{_E6}.1080p.WEBRip.H264-AAA", 1, f"Serie.S01.{_T}", 20, ASK),
    _cas("pack-remux", f"{_E6}.{_B}", 1, "Serie.S01.1080p.BluRay.REMUX.AVC-AAA", 80, NON),
    _cas("pack-hdlight", f"{_E6}.1080p.HDLight.x264-AAA", 1, f"Serie.S01.{_B}", 20, PACK),
    # Disque : « COMPLETE » suivi de la source ; pour une saison, elle est peut-être seulement complète
    *(_cas(f"disque-{fin}", f"Film.2020.{_B}", 8, f"Film.2020.{fin}-AAA", 8, NON)
      for fin in ("COMPLETE.BLURAY", "1080p.COMPLETE.BLURAY.AVC", "1080p.COMPLETE.UHD.BLURAY.AVC", "1080p.BD50.AVC")),
    _cas("remux-disque", "Film.2020.1080p.BluRay.REMUX.AVC-AAA", 30, "Film.2020.1080p.COMPLETE.BLURAY.AVC-AAA", 30, NON),
    _cas("saison-complete-bluray", "Serie.S01.COMPLETE.BluRay.1080p.x264-AAA", 20, f"Serie.S01.{_B}", 20.6, CERTAIN),
    _cas("saison-complete-h264", "Serie.S01.COMPLETE.BluRay.1080p.H264-AAA", 20, f"Serie.S01.{_B}", 20.6, CERTAIN),
    _cas("saison-peut-etre-disque", f"Serie.S01.{_B}", 20, "Serie.S01.COMPLETE.BLURAY.1080p.AVC-AAA", 20.6, ASK),
    # Type donné par le tracker, quand le nom ne dit rien
    *(_cas(f"type-{sorte}-{nom}", f"{contenu}.{nom}", go, f"{contenu}.{la}", go, attendu, type=sorte)
      for contenu, go in (("Film.2020", 8), ("Serie.S01", 20)) for nom, la, sorte, attendu in (
          (_B, "1080p.BluRay.AVC-AAA", "REMUX", NON), (_B, "1080p-AAA", "Full Disc", NON), (_B, "1080p-AAA", "ISO", NON),
          (_B, _B.replace("x264", "DTS.x264"), "REMUX", CERTAIN),
          ("1080p.BluRay.REMUX.AVC-AAA", "1080p.BluRay.AVC-AAA", "REMUX", ASK if go == 8 else CERTAIN))),
    # Le nom court du tracker ne dit rien, même si le tracker donne la résolution et le type
    _cas("nom-court", f"Film.2020.Extended.{_B}", 8, "Film.2020.x264-AAA", 8, ASK, type="BDRip", resolution="1080p"),
    # 10 bits : pas un critère
    _cas("10bit", "Serie.S01.1080p.10bit.WEB.H265-AAA", 20, "Serie.S01.1080p.WEB.H265-AAA", 20, CERTAIN),
    # « 4K » d'une restauration : pas la résolution
    _cas("4k-remastered", f"Film.1982.4K.Remastered.{_B}", 10, f"Film.1982.Remastered.{_B}", 10, ASK),
    _cas("4k-remastered-seul", "Film.1982.4K.Remastered.BluRay.x264-AAA", 10, f"Film.1982.Remastered.{_B}", 10, ASK),
    # Une mention d'un seul côté : « non » dès que la taille ou la TEAM diffère
    *(_cas(f"seul-{contenu}-{mention}-{sens}", f"{contenu}.{a}{_T}", go, f"{contenu}.{b}{_T}".replace("AAA", team), autre, NON)
      for contenu, go in (("Film.2020", 8), ("Serie.S01", 20), ("Serie.S01E05", 1))
      for mention in ("HDR", "DV", "Extended", "IMAX", "3D", "Unrated")
      for sens, a, b in (("ici", f"{mention}.", ""), ("la", "", f"{mention}."))
      for team, autre in (("AAA", go * 1.03), ("BBB", go))),
    *(_cas(f"pack-seul-{mention}-autre-team", f"{_E6}.{mention}.{_T}", 1, f"Serie.S01.{_T}".replace("AAA", "BBB"), 20, NON)
      for mention in ("HDR", "Extended", "IMAX")),
    # Écrit avant la marque de saison
    *(_cas(f"avant-{a}-{b}-{sens}", f"{x}.{_T}", go, f"{y}.{_T}", go, attendu)
      for a, b, go, attendu in (
          ("Serie.Extended.S01", "Serie.S01.Extended", 20, CERTAIN), ("Serie.Extended.S01E05", "Serie.S01E05.Extended", 1, CERTAIN),
          ("Serie.REPACK.S01E05", "Serie.S01E05", 1, ASK), ("Serie.Extended.S01", "Serie.S01", 20, ASK),
          ("Serie.PROPER.S01", "Serie.S01", 20, ASK))
      for sens, x, y in (("ici", a, b), ("la", b, a))),
    # « Remux », mot du titre
    *(_cas(f"remux-{i}-{sens}", x, go, y, go * ecart, attendu) for i, (a, b, go, ecart, attendu) in enumerate((
        (f"Serie.S01E05.The.Remux.{_T}", f"Serie.S01E05.{_T}", 1, 1.03, CERTAIN),
        (f"Serie.S01E05.The.Remux.{_B}", f"Serie.S01E05.{_B}", 1, 1.03, CERTAIN),
        ("Serie.S01E05.The.Remux.1080p.BluRay.AVC-AAA", f"Serie.S01E05.{_B}", 1, 1.03, ASK),
        (f"Film.Remux.2020.{_T}", f"Film.2020.{_T}", 8, 1, ASK), (f"Film.Remux.2020.{_B}", f"Film.2020.{_B}", 8, 1, ASK),
        ("Serie.S01E05.REMUX.1080p.BluRay.AVC-AAA", f"Serie.S01E05.{_B}", 1, 1, NON)))
      for sens, x, y in (("ici", a, b), ("la", b, a))),
    # Source supposée d'après HDLight
    *(_cas(f"hdlight-web-{i}-{sens}", x, 8, y, go, NON) for i, (la, go) in enumerate((("AAA", 8.3), ("BBB", 8)))
      for a, b in (("Film.2020.1080p.HDLight.x264-AAA", f"Film.2020.1080p.WEB.x264-{la}"),)
      for sens, x, y in (("ici", a, b), ("la", b, a))),
    _cas("hdlight-web-pack", f"{_E6}.1080p.HDLight.x264-AAA", 1, "Serie.S01.1080p.WEB.x264-AAA", 20, ASK),
    # Titres d'épisode, de série, de film sans année
    *(_cas(f"episode-{titre}", f"{_E6}.{titre}.{_T}", 1, f"{_E6}.{_T}", 1, attendu) for titre, attendu in (
        ("Extended.Family", CERTAIN), ("The.Proper.Way", CERTAIN), ("The.Uncut.Life", CERTAIN),
        ("the.web.of.uncut.lies", CERTAIN), ("Washington.DC", CERTAIN), ("The.Final.Cut", ASK), ("Le.Titre.EXTENDED", ASK))),
    _cas("episode-titre-pack", f"{_E6}.The.Proper.Way.{_T}", 1, f"Serie.S01.{_T}", 20, PACK),
    _cas("episode-titre-et-tag", f"{_E6}.The.Proper.Way.{_T}", 1, f"{_E6}.The.Proper.Way.REPACK.{_T}", 1, ASK),
    _cas("serie-unrated", f"Unrated.S01.{_T}", 20, f"Unrated.S01.{_T}".replace("AAA", "BBB"), 20.6, ASK),
    _cas("serie-imax", f"Imax.S01.{_T}", 20, f"Imax.S01.{_T}", 20.6, CERTAIN),
    *(_cas(f"titre-{titre}-{fin}", f"{titre}.1080p.WEB.H264-AAA", 8, f"{titre}.{fin}", go, attendu)
      for titre in ("Extended.Family.2023", "The.Proper.Way.2019", "Unrated.2009", "Imax.2020", "The.Uncut.Life.2021",
                    "The.Final.Cut.2004", "DC.League.2022", "Remastered.2018")
      for fin, go, attendu in ((_T, 8, CERTAIN), (_T, 8.3, ASK), (_T.replace("AAA", "BBB"), 8.3, ASK),
                               (f"EXTENDED.{_T}", 8, ASK), (f"EXTENDED.{_T}", 8.3, NON), (f"REPACK.{_T}", 8, ASK))),
]


@pytest.mark.parametrize("local, distant, attendu", [
    ("Film.Extended.2020", "Film.2020.Extended", CERTAIN), ("Film.VERSION.LONGUE.2020", "Film.2020.EXTENDED", CERTAIN),
    ("Film.Extended.2020", "Film.2020", ASK), ("The.Extended.Family", "The.Extended.Family.REPACK", ASK),
    ("Film.Extended.2020", "Film.2020.Unrated", ASK),
    ("Film.Extended", "Film", ASK), ("Film.Extended", "Film.2020.Extended", ASK), ("Film.Extended", "Film.2020", ASK),
    ("Unrated.2009", "Sans.Censure.2009", ASK), ("Unrated.2009.Unrated", "Unrated.2009", ASK),
    ("DC.League.of.Pets.2022", "Krypto.2022", CERTAIN), ("The.Proper.Way.2019", "La.Bonne.Voie.2019", ASK),
])
def test_edition_avant_l_annee(tmp_path, local, distant, attendu):
    """Par le numéro TMDB : ces mots sont peut-être du titre, jamais « non » sur ce seul indice."""
    for i, (ici, la) in enumerate(((local, distant), (distant, local))):
        assert par_tmdb(_local(tmp_path / str(i), f"{ici}.{_B}", 8), (f"{la}.{_B}", 8, {})) == attendu


@pytest.fixture(autouse=True)
def _controles(tmp_path, monkeypatch):
    """Base neuve, CLI chargée, réglages fixes ; le tracker est simulé à chaque appel."""
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "t.db")
    monkeypatch.setattr(db, "_db_existed", False)
    db.init_db()
    dup.charger_cli()
    from common.settings import Load
    Load()
    from unit3dup import config_settings
    monkeypatch.setattr(config_settings.user_preferences, "SIZE_TH", 10)
    monkeypatch.setattr(config_settings.user_preferences, "DUPLICATE_ON", True)
    monkeypatch.setattr(dup, "_duplicate_skip_threshold_pct", lambda: 0.0)
    dup.vider_memoire()
    yield
    dup.vider_memoire()


def _video(chemin: Path, go: float) -> None:
    chemin.parent.mkdir(parents=True, exist_ok=True)
    with open(chemin, "wb") as f:
        f.truncate(int(go * _GO))   # fichier creux


def _local(tmp_path, nom: str, go: float) -> dict:
    """La ligne que l'analyse du dossier produit pour cette release."""
    dossier, nom = _dossier(nom), nom.rstrip("/")
    racine = tmp_path / "source"
    _video(racine / nom / f"{nom}.mkv" if dossier else racine / f"{nom}.mkv", go)
    regles_scan = {"integrale": {"enabled": True}, "complete_or_season": {"enabled": True}}
    (item,) = scan_source(str(racine), [], regles_scan)[0]
    item.update(tmdb_id=7, status="pending")
    return item


def _tracker(*releases):
    """``requests.get`` : les releases (nom, Go, numéro, attributs) que rend le tracker."""
    data = [{"id": numero, "attributes": {"name": nom, "size": int(go * _GO), "tmdb_id": 7, **attributs}}
            for numero, (nom, go, attributs) in enumerate(releases, 1)]
    reponse = MagicMock(status_code=200)
    reponse.json.return_value = {"data": data}
    return patch.object(requests, "get", return_value=reponse)


def _verdict(statut: str) -> str:
    return {"skip": PACK, "duplicate": CERTAIN, "duplicate_ask": ASK}.get(statut, NON)


def par_tmdb(item: dict, *releases) -> str:
    dup.vider_memoire()
    item = dict(item)
    with _tracker(*releases):
        dup._phase4_enrich_releases([item], "gemini", 10.0, 0.0, pending_only=False)
    return _verdict(item["status"])


def par_nom(item: dict, *releases) -> str:
    dup.vider_memoire()
    with _tracker(*releases):
        trouve, info = dup.gemini_duplicate_check(item["path"], "gemini")
    return _verdict(dup._statut(info)) if trouve else NON


def par_cli(item: dict, *releases) -> bool:
    from unit3dup.duplicate import Duplicate
    controle = Duplicate(dup._media_for_scan_path(item["path"]), "gemini",
                         argparse.Namespace(notitle=None))
    with patch.object(controle, "_print_output"), _tracker(*releases):
        return any(controle._process_tracker_data(t) for t in requests.get("faux").json()["data"])


@pytest.mark.parametrize("local, go, distant, go_distant, attributs, attendu", VRAIS + AUTRES + LANGUE + DOUTEUX + PACKS + VERSIONS)
def test_les_trois_controles(tmp_path, local, go, distant, go_distant, attributs, attendu):
    item = _local(tmp_path, local, go)
    release = (distant, go_distant, attributs)
    assert (par_tmdb(item, release), par_nom(item, release), par_cli(item, release)) == (
        attendu, attendu, attendu != NON)


def test_assez_de_vrais_doublons():
    assert len(VRAIS) >= 25 and all(c.values[-1] != NON for c in VRAIS)


# ── Le tableau : « Déjà UP », collection, pack ───────────────────────────────

def _analyser(item: dict, releases: list, par_chemin=None, miens=()) -> dict:
    """apply_duplicate_checks : *releases* pour le numéro TMDB, *par_chemin* pour le nom."""
    inventaire = [{"tracker_id": str(i)} for i in miens]
    lues = [regles().release_gemini(i, {"name": n, "size": int(go * _GO)})
            for i, (n, go) in enumerate(releases, 1)]

    def recherche(chemin, _tracker_nom):
        trouve = (par_chemin or {}).get(Path(chemin).stem if Path(chemin).is_file() else Path(chemin).name)
        if not trouve:
            return False, None
        numero, niveau, delta = trouve
        return True, {"tracker_id": numero, "name": f"Release {numero}", "niveau": niveau,
                      "raison": "taille", "delta_pct": delta}

    with patch.object(dup, "default_tracker_name", return_value="gemini"), \
            patch.object(dup, "_adresse_gemini", return_value="https://tracker.invalid"), \
            patch.object(dup, "gemini_releases_for_tmdb_id", return_value=lues), \
            patch.object(dup, "gemini_duplicate_check", side_effect=recherche), \
            patch("core.gemini_inventory.get_inventory_list", return_value=inventaire):
        return dup.apply_duplicate_checks([item])[0][0]


def test_deja_up_seulement_pour_la_release_en_cause(tmp_path):
    """Mon 1080p en ligne ne fait pas de mon 2160p une release « Déjà UP »."""
    item = _local(tmp_path, "Film.2020.2160p.WEB.H264-AAA", 8)
    releases = [(f"{_F}-AAA", 4), ("Film.2020.2160p.WEB.H264-BBB", 8.2)]
    ligne = _analyser(item, releases, miens=[1])
    assert (ligne["status"], ligne["duplicate"]["tracker_id"]) == ("duplicate_ask", "2")
    assert ligne["duplicate"]["url"] == "https://tracker.invalid/torrents/2"
    assert ligne["duplicate"]["raison"] == "taille"


def test_deja_up_quand_la_release_en_cause_est_a_moi(tmp_path):
    item = _local(tmp_path, f"{_F}-AAA", 8)
    ligne = _analyser(item, [(f"{_F}-AAA", 8)], miens=[1])
    assert (ligne["status"], ligne["tracker_id"]) == ("inventory", "1")
    assert ligne["tracker_url"] == "https://tracker.invalid/torrents/1"


def test_deja_up_si_une_autre_release_sure_est_a_moi(tmp_path):
    item = _local(tmp_path, f"{_F}-AAA", 8)
    ligne = _analyser(item, [(f"{_F}-AAA", 8), (f"{_F}-AAA", 8.05)], miens=[2])
    assert (ligne["status"], ligne["tracker_id"]) == ("inventory", "2")


@pytest.mark.parametrize("miens, statut", [([1], "inventory"), ([2], "skip")])
def test_episode_et_pack(tmp_path, miens, statut):
    """Le pack qui bloque est à moi : « Déjà UP » ; un autre de mes épisodes ne compte pas."""
    item = _local(tmp_path, f"{_E}-AAA", 1)
    ligne = _analyser(item, [(f"{_S}-BBB", 20), ("Serie.S01E01.1080p.WEB.H264-AAA", 1)], miens=miens)
    assert ligne["status"] == statut


def test_pack_trouve_par_le_nom(tmp_path):
    item = _local(tmp_path, f"{_E}-AAA", 1)
    del item["tmdb_id"]
    with _tracker((f"{_S}-BBB", 20, {})), \
            patch.object(dup, "default_tracker_name", return_value="gemini"):
        ligne = dup.apply_duplicate_checks([item])[0][0]
    assert (ligne["status"], ligne["duplicate_source"], ligne["duplicate"]["raison"]) == (
        "skip", "season_pack", "pack_saison")


def _collection(tmp_path, **champs) -> dict:
    dossier = tmp_path / "Saga.Trilogie.1080p.WEB.H264-AAA"
    films = [dossier / f"Saga.{n}.1080p.WEB.H264-AAA.mkv" for n in ("Un", "Deux", "Trois")]
    for film in films:
        _video(film, 1)
    return {"id": "c", "path": str(dossier), "name": dossier.name, "type": "collection",
            "files": [str(f) for f in films], "status": "pending", **champs}


def _films(*niveaux) -> dict:
    return {f"Saga.{nom}.1080p.WEB.H264-AAA": (str(i), niveau, 0.0 if niveau == CERTAIN else 3.0)
            for i, (nom, niveau) in enumerate(zip(("Un", "Deux", "Trois"), niveaux), 1) if niveau}


@pytest.mark.parametrize("niveaux, statut, trouves", [
    ((CERTAIN, None, None), "duplicate_ask", 1),
    ((CERTAIN, CERTAIN, None), "duplicate_ask", 2),
    ((CERTAIN, CERTAIN, ASK), "duplicate_ask", 3),
    ((CERTAIN, CERTAIN, CERTAIN), "duplicate", 3),
])
def test_collection_film_par_film(tmp_path, niveaux, statut, trouves):
    ligne = _analyser(_collection(tmp_path), [], _films(*niveaux))
    assert ligne["status"] == statut
    info = ligne["duplicate"]
    assert (info["raison"], info["trouves"], info["total"]) == ("collection", trouves, 3)


@pytest.mark.parametrize("miens, statut", [
    ([1], "duplicate_ask"), ([1, 2], "duplicate_ask"), ([1, 2, 3], "inventory")])
def test_collection_deja_up_seulement_si_tout_est_a_moi(tmp_path, miens, statut):
    niveaux = (CERTAIN, CERTAIN, CERTAIN) if len(miens) == 3 else (CERTAIN, None, None)
    assert _analyser(_collection(tmp_path), [], _films(*niveaux), miens=miens)["status"] == statut


def test_collection_en_ligne_entiere(tmp_path):
    entiere = {"Saga.Trilogie.1080p.WEB.H264-AAA": ("9", CERTAIN, 0.0)}
    ligne = _analyser(_collection(tmp_path), [], entiere)
    assert (ligne["status"], ligne["duplicate"]["tracker_id"]) == ("duplicate", "9")


def test_dossier_de_collection_pris_pour_un_film(tmp_path):
    """La release d'un seul film, trouvée par le nom du dossier, n'est pas la collection."""
    seul = {"Saga.Trilogie.1080p.WEB.H264-AAA": ("9", ASK, 66.0)}
    assert _analyser(_collection(tmp_path), [], seul)["status"] == "pending"


def test_numero_tmdb_d_un_film_ne_juge_pas_la_collection(tmp_path):
    ligne = _analyser(_collection(tmp_path, tmdb_id=7), [("Saga.Un.1080p.WEB.H264-AAA", 1)])
    assert ligne["status"] == "pending" and ligne["gemini_releases"]


def test_nouveau_numero_tmdb_rejuge_un_film(tmp_path):
    item = _local(tmp_path, f"{_F}-AAA", 8)
    with _tracker((f"{_F}-AAA", 8, {})), \
            patch.object(dup, "default_tracker_name", return_value="gemini"), \
            patch.object(dup, "_adresse_gemini", return_value="https://tracker.invalid"):
        ligne = dup.apply_phase4_checks([item])[0]
    assert (ligne["status"], ligne["duplicate_source"]) == ("duplicate", "tmdb_id")
    assert ligne["duplicate"]["url"] == "https://tracker.invalid/torrents/1"


# ── Film renommé : le numéro TMDB suffit ─────────────────────────────────────

_LOCAL = "Battante.2019.MULTi.VFI.1080p.BluRay.HDLight.AC3.5.1.x264-GrpHD"
_DISTANT = "Overcomer.2019.MULTi.VFF.1080p.BluRay.DD5.1.x264-GrpHD"


def test_film_renomme(tmp_path, monkeypatch):
    item = _local(tmp_path, _LOCAL, 3.15)
    assert par_tmdb(item, (_DISTANT, 3.15, {})) == CERTAIN
    # La CLI : titres différents, mais le dashboard lui donne le numéro TMDB
    assert not par_cli(item, (_DISTANT, 3.15, {}))
    monkeypatch.setenv("U3D_TMDB_ID", "7")
    assert par_cli(item, (_DISTANT, 3.15, {}))


@pytest.mark.parametrize("nom, miens, statut", [
    (_DISTANT, [1], "inventory"),
    (_DISTANT, [], "duplicate"),
    (_DISTANT.replace("MULTi.VFF", "VOSTFR"), [1], "pending"),
    (_DISTANT.replace("1080p", "REPACK.1080p"), [1], "duplicate_ask"),
])
def test_film_renomme_deja_up(tmp_path, nom, miens, statut):
    ligne = _analyser(_local(tmp_path, _LOCAL, 3.15), [(nom, 3.15)], miens=miens)
    assert ligne["status"] == statut


# ── Lectures ─────────────────────────────────────────────────────────────────

def test_anciens_verdicts_oublies(tmp_path):
    assert dup._dup_cache_key(str(tmp_path), "gemini").startswith("v5|gemini|")


@pytest.mark.parametrize("nom, attendue", [
    (f"{_F}-AAA", "AAA"), (f"{_F}-AAA.mkv", "AAA"), (f"{_F}-AAA [FR]", "AAA"),
    (f"{_F}.AAA", "AAA"), ("Film (2020) Bluray-1080p", ""), ("Film (2020) WEBDL-1080p", ""),
    ("Film (2020) HDTV-720p", ""), ("Film (2020) Remux-2160p", ""), ("Film (2020) WEBDL-4K", ""), ("Film.2020.1080p.WEB-DL.x264", ""), ("Film.2020.MULTi.VF2", ""),
    ("Film.2020.1080p.BluRay.DTS-HD", ""), ("Film.2020.1080p.WEB.H264-NOGRP", ""),
])
def test_team(nom, attendue):
    assert regles().team(nom) == attendue


@pytest.mark.parametrize("attributs, attendue", [
    ({}, ""), ({"category_id": 13}, "film"), ({"category_id": "15"}, "serie"),
    ({"category": "Séries"}, "serie"), ({"category": "Movie"}, "film"), ({"category": "Jeux"}, ""),
    ({"category_id": 3}, ""),
])
def test_categorie(attributs, attendue):
    assert regles().release_gemini(1, {"name": "Film", **attributs})["categorie"] == attendue


def test_categories_du_tracker_a_jour():
    from common.trackers.gemini import gemini_data
    attendues = {n: ("film" if c.startswith("movie") else "serie")
                 for c, n in gemini_data["CATEGORY"].items() if c.startswith(("movie", "tv"))}
    assert regles()._CATEGORIES == attendues


def test_saison_zero_meme_motif_que_la_cli():
    from common import title
    assert regles().SAISON_ZERO_RE.pattern == title._SEASON_ZERO_RE.pattern
    assert regles().lire_nom("James.Bond.007.Skyfall.1080p")[2] is None


def test_raisons_affichees():
    """Chaque raison rendue par les règles a son texte dans le tableau."""
    js = (Path(__file__).resolve().parents[1] / "static" / "js" / "dashboard-scan.js").read_text(encoding="utf-8")
    for raison in ("meme_team", "meme_team_version", "meme_team_taille", "taille", "pack_saison", "pack_partiel",
                   "pack_incertain", "categorie", "collection",
                   "meme_fichier", "meme_nom", "version", "info_manquante"):
        assert f"{raison}:" in js, raison
    assert "_dupCauseHtml(item)" in js


# ── Même nom, même taille : toujours un doublon certain ──────────────────────

_NOMS = sorted({c.values[0] for c in VRAIS + AUTRES + LANGUE + DOUTEUX + PACKS + VERSIONS})


@pytest.mark.parametrize("attributs", [
    {}, {"category_id": 1, "type": "WEB"},
    {"category_id": 2, "season_number": 9, "episode_number": 9, "type": "BDRip"},
], ids=["sans", "film", "serie"])
@pytest.mark.parametrize("nom", _NOMS)
def test_meme_nom_meme_taille(tmp_path, nom, attributs):
    item = _local(tmp_path, nom, 2)
    release = (nom.rstrip("/"), 2, attributs)
    assert (par_tmdb(item, release), par_nom(item, release), par_cli(item, release)) == (
        CERTAIN, CERTAIN, True)


# ── Réponses incomplètes du tracker ──────────────────────────────────────────

_ABIMEES = [
    None,
    {"id": 1},
    {"id": 2, "attributes": None},
    {"id": 3, "attributes": {"name": None, "size": 8 * _GO}},
    {"id": 4, "attributes": {"name": f"{_F}-BBB", "size": None, "tmdb_id": None, "resolution": None}},
    {"id": 5, "attributes": {"name": f"{_F}-CCC", "size": "beaucoup", "type": 3, "files": "x"}},
    {"id": 6, "attributes": {"name": f"{_F}-DDD", "size": str(8 * _GO), "season_number": "", "igdb_id": None}},
]


@pytest.mark.parametrize("passer", [True, False])
def test_reponse_incomplete(tmp_path, monkeypatch, passer):
    """Une release illisible est sautée, les autres restent jugées ; aucune exception."""
    from unit3dup import config_settings
    from unit3dup.duplicate import Duplicate
    monkeypatch.setattr(config_settings.user_preferences, "SKIP_DUPLICATE", passer)
    monkeypatch.setattr("builtins.input", lambda *a: "s")
    item = _local(tmp_path, f"{_F}-AAA", 8)
    donnees = _ABIMEES + [{"id": 9, "attributes": {"name": f"{_F}-AAA", "size": 8 * _GO, "tmdb_id": 7}}]
    reponse = MagicMock(status_code=200)
    reponse.json.return_value = {"data": donnees}
    with patch.object(requests, "get", return_value=reponse):
        ligne = dict(item)
        echecs, _ = dup._phase4_enrich_releases([ligne], "gemini", 10.0, 0.0, pending_only=False)
        trouve, info = dup.gemini_duplicate_check(item["path"], "gemini")
        controle = Duplicate(dup._media_for_scan_path(item["path"]), "gemini",
                             argparse.Namespace(notitle=None))
        assert controle.search({"data": donnees})
        assert controle.search({"data": None}) is False
    assert not echecs and ligne["status"] == "duplicate" and ligne["duplicate"]["tracker_id"] == "9"
    assert trouve and str(info["tracker_id"]) == "9"


# ── Envoi confirmé par l'utilisateur ─────────────────────────────────────────

@pytest.mark.parametrize("passer", [True, False])
def test_cli_laisse_passer_ce_qui_a_ete_montre(tmp_path, monkeypatch, passer):
    from unit3dup import config_settings
    from unit3dup.duplicate import Duplicate
    monkeypatch.setattr(config_settings.user_preferences, "SKIP_DUPLICATE", passer)
    questions = []
    monkeypatch.setattr("builtins.input", lambda *a: questions.append(1) or "s")
    item = _local(tmp_path, f"{_F}-AAA", 8)
    montree = {"id": 1, "attributes": {"name": f"{_F}-AAA", "size": 8 * _GO}}
    nouvelle = {"id": 2, "attributes": {"name": f"{_F}-BBB", "size": 8 * _GO}}
    controle = Duplicate(dup._media_for_scan_path(item["path"]), "gemini", argparse.Namespace(notitle=None))
    monkeypatch.setenv("U3D_DOUBLONS_CONFIRMES", "1,7")
    with patch.object(controle, "_print_output"):
        assert controle.search({"data": [montree]}) is False and not questions
        # Un doublon que le tableau n'a pas montré reste traité comme avant
        assert controle.search({"data": [montree, nouvelle]}) is True
    assert bool(questions) is not passer


def test_releases_montrees():
    from routes.jobs import _releases_montrees
    info = {"tracker_id": 4, "matches": [{"tracker_id": "4"}, {"tracker_id": 5}]}
    for statut, attendues in (("duplicate", ["4", "5"]), ("duplicate_ask", ["4", "5"]),
                              ("pending", []), ("skip", [])):
        assert _releases_montrees({"status": statut, "duplicate": info}) == attendues
    assert _releases_montrees({"status": "duplicate"}) == []


def test_collection_montre_les_releases_de_chaque_film(tmp_path):
    ligne = _analyser(_collection(tmp_path), [], _films(CERTAIN, ASK, None))
    assert len(ligne["duplicate"]["matches"]) == 2


# ── « Déjà UP » et changement de numéro TMDB ─────────────────────────────────

def test_un_doublon_incertain_reste_a_confirmer(tmp_path):
    ligne = _analyser(_local(tmp_path, f"{_F}-AAA", 8), [(f"{_F}-AAA", 8.4)], miens=[1])
    assert (ligne["status"], ligne["duplicate"]["mienne"]) == ("duplicate_ask", True)


def test_nouveau_numero_tmdb_libere_un_deja_up(tmp_path):
    item = _local(tmp_path, f"{_F}-AAA", 8)
    ligne = _analyser(item, [(f"{_F}-AAA", 8)], miens=[1])
    assert ligne["status"] == "inventory"
    with patch.object(dup, "default_tracker_name", return_value="gemini"), \
            patch.object(dup, "gemini_releases_for_tmdb_id", return_value=[]), \
            patch("core.gemini_inventory.get_inventory_list", return_value=[{"tracker_id": "1"}]):
        ligne = dup.apply_phase4_checks([{**ligne, "tmdb_id": 8}])[0]
    assert ligne["status"] == "pending" and "duplicate" not in ligne and "tracker_url" not in ligne


def test_deja_up_par_le_chemin_non_touche(tmp_path):
    item = {**_local(tmp_path, f"{_F}-AAA", 8), "status": "inventory", "duplicate_source": "inventory"}
    with patch.object(dup, "default_tracker_name", return_value="gemini"), \
            patch.object(dup, "gemini_releases_for_tmdb_id", return_value=[]):
        assert dup.apply_phase4_checks([item])[0]["status"] == "inventory"


def test_video_pas_relue_quand_le_dashboard_l_a_lue(tmp_path):
    from unit3dup.duplicate import Duplicate
    item = _local(tmp_path, f"{_S}-AAA", 2)
    controle = Duplicate(dup._media_for_scan_path(item["path"]), "gemini", argparse.Namespace(notitle=None))
    controle.video = None       # lue hors de la boucle : un pack n'a pas de vidéo seule
    with patch.object(regles(), "video_locale", side_effect=AssertionError("relu")):
        assert controle.fiche().video is None


# ── Infobulle ────────────────────────────────────────────────────────────────

def test_infobulle(tmp_path):
    """Ce que le serveur donne à la page : le seuil qui a servi, les tailles, la raison."""
    ligne = _analyser(_local(tmp_path, _LOCAL, 3.15), [(_DISTANT, 3.154)])
    info = ligne["duplicate"]
    assert (info["name"], info["raison"], info["par"], info["seuil"]) == (
        _DISTANT, "meme_team_version", "tmdb", 1.0)
    assert (info["local_gb"], info["size_gb"], info["delta_pct"] < 1, "size_th" in info) == (3.15, 3.15, True, False)


@pytest.mark.parametrize("go, raison, seuil", [
    (3.4, "meme_team_taille", None),    # aucun seuil n'a décidé
    (3.15, "meme_nom", 1.0),
])
def test_infobulle_seuil(tmp_path, go, raison, seuil):
    info = _analyser(_local(tmp_path, _LOCAL, 3.15), [(_LOCAL, go)])["duplicate"]
    assert (info["raison"], info["seuil"]) == (raison, seuil)


def test_infobulle_texte():
    web = Path(__file__).resolve().parents[1] / "static"
    js = (web / "js" / "dashboard-scan.js").read_text(encoding="utf-8")
    assert "jobs.duplicate.hint" not in js and "size_th" not in js and "dupTitle" not in js
    for langue in ("fr", "en", "es", "it", "de"):
        textes = json.loads((web / "locales" / f"{langue}.json").read_text(encoding="utf-8"))
        assert "jobs.duplicate.hint" not in textes
        for cle in ("gap", "threshold", "same_tmdb", "mine", "reason.same_team_version"):
            assert textes[f"jobs.duplicate.{cle}"], (langue, cle)


def test_taille_locale_en_go(tmp_path):
    item = _local(tmp_path, f"{_E}-AAA", 0.5)
    with _tracker((f"{_E}-AAA", 0.5, {})):
        assert dup.gemini_duplicate_check(item["path"], "gemini")[1]["local_gb"] == 0.5


@pytest.mark.parametrize("local, distant", [
    ("기생충.1080p.BluRay.x264-AAA", "버닝.1080p.BluRay.x264-AAA"),
    ("かき.1080p.BluRay.x264-AAA", "がき.1080p.BluRay.x264-AAA"),
])
def test_titres_non_latins(tmp_path, local, distant):
    """Deux titres différents ne sont pas le même nom : jamais certain par le nom."""
    assert not regles()._meme_nom(local, distant) and regles()._meme_nom(local, local + ".mkv")
    item = _local(tmp_path, local, 8)
    release = (distant, 8, {})
    assert CERTAIN not in (par_tmdb(item, release), par_nom(item, release))


def test_langue_lue_dans_le_nom():
    from unit3dup.comparaison import _langue
    # Sans année ni saison : « French » suivi d'un mot du titre n'est pas une langue
    assert _langue("French.Exit.VOSTFR.1080p.WEB.H264-AAA") == {"ST"}
    assert _langue("French.Exit.2020.VOSTFR.1080p.WEB.H264-AAA") == {"ST"}
    assert _langue("The.French.Village.S01E04.1080p.WEB.H264-AAA") == set()
    assert _langue("Serie.S01.FRENCH.1080p.WEB.H264-AAA") == {"VF"}
    assert _langue("Serie.S01.SUBFRENCH.1080p.WEB.H264-AAA") == {"ST"}
    assert _langue("SERIE.S01E04.THE.FRENCH.VOSTFR.1080P.WEB.H264-AAA") == {"DOUTE"}
    assert _langue("The.French.Village.S01.VOSTFR.1080p.WEB.H264-AAA") == {"ST"}
    assert _langue("Serie.S01E04.French.Kiss.VOSTFR.1080p.WEB.H264-AAA") == {"ST"}
    assert _langue("The.French.2020.VOSTFR.1080p.WEB.H264-AAA") == {"ST"}
    assert _langue("Serie.S01E04.Multi.Pass.VOSTFR.1080p.WEB.H264-AAA") == {"DOUTE"}
    assert _langue("Multi.Pass.S01.VOSTFR.1080p.WEB.H264-AAA") == {"ST"}
    assert _langue("Multi.2020.VOSTFR.1080p.WEB.H264-AAA") == {"ST"}
    assert _langue("Serie.S01.Multi.1080p.WEB.H264-AAA") == {"MULTI", "VF"}
    assert _langue("Serie.S01E04.The.Web.Of.French.Lies.1080p.WEB.H264-AAA") == set()
    assert _langue("SERIE.S01.FRENCH.DDP5.1.WEB.H264-AAA") == {"VF"}
    assert _langue("Film (2020) French Multi-Subs 1080p") == {"VF"}


@pytest.mark.parametrize("nom", ["Le Film VF et VOSTFR S01", "Le.Film.VF.et.VOSTFR.S01", "le.film.vf.et.vostfr.s01"])
def test_langue_dans_le_titre_lu(tmp_path, nom):
    """Par le numéro TMDB seulement : guessit garde « VF et » dans le titre, les noms ne se valent pas."""
    ici, la = f"{nom}.{_T}", f"Le.Film.S01.VFF.{_T}"
    assert par_tmdb(_local(tmp_path / "a", f"{ici}/", 20), (la, 20, {})) == ASK
    assert par_tmdb(_local(tmp_path / "b", la, 20), (ici, 20, {})) == ASK


def test_pack_incertain_montre_sans_taille(tmp_path):
    """Un pack à vérifier est montré même si le tracker ne donne pas sa taille, jamais ignoré."""
    item = _local(tmp_path, f"{_E6}.VFF.{_T}", 1)
    ligne = _analyser(item, [(f"Serie.S01.MULTi.VFF.{_T}", 0)])
    assert (ligne["status"], ligne["duplicate"]["raison"]) == ("duplicate_ask", "pack_incertain")
