# -*- coding: utf-8 -*-
"""Le nom envoyé et ses doutes. Les règles sont celles de ``release_normalizer`` ; ici,
seulement ce qu'on leur donne : MediaInfo, dossiers parents, pays d'origine, choix faits."""
import os
import re

from common import config_settings
from moteur.tronc.demande import Demande
from unit3dup.media import Media
from unit3dup.release_normalizer import (A_LA_MAIN_CODES, CONFIRMABLES, normalize_release_name,
                                         numbering_category, release_doubts, series_folder_name)

RAISONS = {"doublage": "doublage non prouvé : VFF supposé", "film_ou_episode": "film ou épisode ?"}
A_LA_MAIN = ("numérotation sans règle : à envoyer à la main sur le site "
             "(ou corriger le nom : un seul SxxEyy ou Sxx, ou l'année d'un film)")


def origine_francaise(fiche) -> str:
    """Pays d'une œuvre en langue originale française selon sa fiche TMDB ; « » sinon.

    Une fiche de recherche de film ne donne pas le pays : « FR » est alors retenu.
    """
    if getattr(fiche, "original_language", None) != "fr":
        return ""
    pays = getattr(fiche, "origin_country", None) or [
        p.get("iso_3166_1") if isinstance(p, dict) else p.iso_3166_1
        for p in getattr(fiche, "production_countries", None) or []]
    return ",".join(filter(None, pays)) or "FR"


class Nom:
    def __init__(self, media: Media, demande: Demande):
        self._media, self._demande = media, demande
        self.film = media.category == "movie"   # supposé, puis confirmé par la fiche TMDB
        self.origine = ""                       # pays lu sur la fiche TMDB

    def classer(self) -> None:
        """Film ou série selon la numérotation, avant la recherche TMDB (« Room.237 », SxxEyy saisi)."""
        media = self._media
        if self._demande.tmdb_genre:    # film d'une collection : la fiche confirmée décide
            media.category = self._demande.tmdb_genre
        else:
            nom = self.calculer()
            genre = numbering_category(nom, media.torrent_path, nom in self._demande.noms_confirmes)
            if genre == "tv" or genre == "movie" and media.category == "tv":
                media.category = genre
        self.film = media.category == "movie"

    def doute(self, nom: str) -> str:
        """Pourquoi ce nom ne peut pas partir ; « » s'il le peut. ``A_LA_MAIN`` ne se confirme pas."""
        confirme = nom in self._demande.noms_confirmes
        doutes = release_doubts(nom, self._media.torrent_path, self.film, confirme)
        if any(d in A_LA_MAIN_CODES for d in doutes):
            return A_LA_MAIN
        return " ; ".join(RAISONS[d] for d in doutes if not (confirme and d in CONFIRMABLES))

    def fiche_peut_lever(self, doute: str) -> bool:
        """La fiche TMDB, lue plus tard, peut encore lever ce doute (VFF → VOF)."""
        demande = self._demande
        return doute == RAISONS["doublage"] and not (demande.nom or demande.noms or demande.tmdb_origine)

    def _choisi(self, affiche: str) -> str:
        """Le nom choisi dans le dashboard, « » sinon. Ses clés sont des noms du disque sans extension."""
        media, noms = self._media, self._demande.noms
        source = media.torrent_name
        if not os.path.isdir(media.torrent_path):
            source = os.path.splitext(source)[0]
        cles = [affiche, source]
        if not media.torrent_pack:      # d'un pack, la vidéo modèle n'est qu'un épisode
            cles.append(os.path.splitext(os.path.basename(media.file_name))[0])
        for cle in cles:
            if cle.replace(" ", ".") in noms:
                return noms[cle.replace(" ", ".")]
        return self._demande.nom.strip()

    def calculer(self) -> str:
        media, demande = self._media, self._demande
        affiche = media.display_name.replace(" ", ".")
        choisi = self._choisi(affiche)
        if choisi:
            return choisi

        serie = media.category == "tv"
        pack = serie and bool(media.torrent_pack)
        # Année ou tags manquants : au plus deux dossiers au-dessus de celui de la vidéo
        parents, dossier = [], os.path.dirname(media.file_name)
        for _ in range(2):
            dessus = os.path.dirname(dossier)
            if dessus == dossier:
                break
            parents.append(os.path.basename(dessus))
            dossier = dessus
        # « Saison 1 » sans titre : le dossier parent, si c'est bien celui de la série
        dossier_serie = None
        if pack and os.path.isdir(media.torrent_path):
            dossier_serie = series_folder_name(
                media.torrent_path, [config_settings.user_preferences.WATCHER_PATH, *demande.dossiers_source])
        pays = {p.strip().upper() for p in (demande.tmdb_origine.strip() or self.origine).split(",")}

        nom = normalize_release_name(
            affiche, media.mediafile.info or None, media.mediafile.is_silent,
            tv_year=media.release_year if serie else None, torrent_pack=pack,
            parent_names=parents or None, series_folder=dossier_serie, francais="FR" in pays)
        if "FR" in pays:
            nom = re.sub(r"(?<![A-Za-z])VFF(?![A-Za-z])", "VOF", nom)
        if "CA" in pays:
            nom = re.sub(r"(?<![A-Za-z])VFQ(?![A-Za-z])", "VOQ", nom)
        return nom
