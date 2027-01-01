# -*- coding: utf-8 -*-
"""Ce qu'il y a sur le disque : film, série ou pack, et la vidéo qui sert de modèle."""
import os
import re

from common.resultat import Resultat
from common.utility import ManageTitles
from moteur.tronc.livraison import Arret
from unit3dup.media import Media

# Lu sur le seul nom de la release : un dossier parent « Saison_02 » ne fait pas un pack
_PACK = re.compile(
    r"(S\d+(?!.*E\d+))"                     # S05 sans épisode
    r"|(S\d+E\d+-E?\d+)"                    # S05E01-E05
    r"|(?:S(?:ea|ai)son[.\s_\-]*\d+)"       # Saison 05, Season 2
    r"|(?:(?:Second|Third|Fourth|Fifth|Sixth|Seventh|Eighth|Ninth|Tenth)[.\s_\-]+Season)",
    re.IGNORECASE)
_NUMEROS = re.compile(r"\{(imdb|tmdb|igdb)-(\d+)}")


def _videos(dossier: str) -> "list[str]":
    """Chemins relatifs, séparés par « / »."""
    return [os.path.relpath(os.path.join(racine, fichier), dossier).replace("\\", "/")
            for racine, _, fichiers in os.walk(dossier) for fichier in fichiers
            if ManageTitles.filter_ext(fichier)]


def lire(chemin: str) -> Media:
    """``Arret`` : ce n'est pas une vidéo, ou il n'y a rien."""
    chemin = os.path.abspath(chemin)
    dossier = os.path.isdir(chemin)
    nom = os.path.basename(chemin)
    if not os.path.exists(chemin):
        raise Arret(Resultat.ERREUR, "fichier ou dossier introuvable, rien n'est parti")
    media = Media(folder=chemin, subfolder="") if dossier else Media(os.path.dirname(chemin), nom)
    if media.category not in ("movie", "tv"):
        raise Arret(Resultat.IGNORE, "ni un film ni une série, rien n'est parti")
    if dossier:
        videos = _videos(chemin)
        if not videos:
            raise Arret(Resultat.ERREUR, "aucune vidéo dans ce dossier, rien n'est parti")
        # Hors des dossiers annexes (Bonus, Sample…) si possible
        modele = next((v for v in videos if not any(map(ManageTitles.is_aux_dir, v.split("/")[:-1]))), videos[0])
        media.file_name = os.path.join(chemin, modele)
    else:
        media.file_name = chemin
    media.torrent_name = nom
    media.torrent_pack = media.category == "tv" and bool(
        _PACK.search(nom) or ManageTitles.is_tv_integrale(media.title_sanitized))

    affiche = re.sub(r"[\[\]()]", "", ManageTitles.clean_text(nom if dossier else os.path.splitext(nom)[0]))
    media.tmdb_id = media.imdb_id = 0
    for genre, numero in _NUMEROS.findall(media.file_name):
        setattr(media, f"{genre}_id", int(numero))
        affiche = affiche.replace(f"{genre}-{numero}", "")
    media.display_name = affiche
    return media


def langue_voulue(media: Media, preferee: str) -> bool:
    """La préférence « langue » : toujours vrai avec « all », ou sans langue connue."""
    voulues = ManageTitles.convert_iso(preferee.upper())
    return (not media.audio_languages or preferee.upper() == "ALL"
            or any(langue in media.audio_languages for langue in voulues))
