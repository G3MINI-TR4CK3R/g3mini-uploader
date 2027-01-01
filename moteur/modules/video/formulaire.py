# -*- coding: utf-8 -*-
"""Les champs envoyés au tracker, et le NFO."""
import os
import tempfile

from common import config_settings
from common.mediainfo import MediaFile
from common.resultat import Resultat
from common.trackers.data import equipe_enregistree, equipes_enregistrees
from common.trackers.gemini_categories import resolve_gemini_video_category
from common.trackers.trackers import TRACKData
from common.utility import ManageTitles
from moteur.modules.video.nom import A_LA_MAIN
from moteur.tronc.livraison import Arret
from unit3dup.media import Media
from unit3dup.pvtTracker import Uploader
from unit3dup.pvtVideo import Video
from unit3dup.release_normalizer import numbering_doubt, single_season, written_numbering


def _numeros(media: Media, nom: str) -> tuple:
    """(saison, épisode). Une intégrale : 0 et 0 ; un pack de spéciaux : 0 et 1."""
    source = media.torrent_name
    if numbering_doubt(source):     # seul le nom envoyé donne les numéros : rien n'est calculé
        ecrits = written_numbering(nom)
        if not ecrits:
            raise Arret(Resultat.A_CONFIRMER, f"{A_LA_MAIN} — rien n'est parti")
        saison, episode = ecrits
        return saison, int(saison == 0) if episode is None else episode
    integrale = ManageTitles.is_tv_integrale(source) or ManageTitles.is_tv_integrale(media.display_name)
    seule = single_season(source) if integrale else None    # « S01.INTEGRALE » : le pack de cette saison
    if integrale and seule is None:
        return 0, 0
    saison = media.guess_season if seule is None else seule
    numeros = saison, int(saison == 0) if media.torrent_pack else media.guess_episode
    if any(isinstance(n, list) for n in numeros):
        raise Arret(Resultat.A_CONFIRMER, f"{A_LA_MAIN} — rien n'est parti")
    return numeros


def remplir(media: Media, nom: str, tracker: str, fiche, video: Video, genres: list, genre_tv) -> dict:
    """``Arret`` si le type ou les numéros ne se lisent pas."""
    donnees = TRACKData.load_from_module(tracker_name=tracker)
    preferences = config_settings.user_preferences
    categorie = donnees.category.get(resolve_gemini_video_category(media.category, genres, genre_tv))
    if categorie is None:
        categorie = donnees.category.get(media.category)

    # Le nom envoyé fait foi : le type doit s'y lire, et un seul support y figurer
    supports = donnees.video_supports(nom)
    if len(supports) > 1:
        raise Arret(Resultat.ERREUR, f"deux supports dans le nom « {nom} » ({' et '.join(supports)}) : "
                                     f"n'en garder qu'un, rien n'est parti")
    genre = donnees.video_type(nom)
    if genre is None:
        raise Arret(Resultat.ERREUR, f"type introuvable : le nom « {nom} » n'indique aucune "
                                     f"source reconnue (WEB, BluRay, DVD, HDTV…), rien n'est parti")
    champs = {
        "name": nom, "description": video.description, "mediainfo": video.mediainfo,
        "category_id": categorie, "type_id": genre,
        "resolution_id": donnees.resolution[media.screen_size or media.resolution],
        "tmdb": fiche.video_id, "imdb": fiche.imdb_id or 0, "tvdb": "0", "mal": "0", "igdb": "0",
        "keywords": fiche.keywords_list, "anonymous": int(preferences.ANON),
        # Liste des équipes vide : la préférence décide
        "personal_release": int(equipe_enregistree(nom) if equipes_enregistrees() else preferences.PERSONAL_RELEASE),
    }
    if media.category == "tv":      # le tracker les interdit hors série
        champs["season_number"], champs["episode_number"] = _numeros(media, nom)
    return champs


def nfo(media: Media) -> "bytes | None":
    """Le NFO présent, sinon celui de MediaInfo. Rien n'est écrit à côté des fichiers."""
    chemin = media.torrent_path if media.torrent_pack else media.file_name
    try:
        if os.path.isdir(chemin):
            fichiers = os.listdir(chemin)
            present = next((f for f in fichiers if f.lower().endswith(".nfo")), None)
            video = next((f for f in fichiers if ManageTitles.filter_ext(f)), None)
            present, video = (f and os.path.join(chemin, f) for f in (present, video))
        else:       # un pack peut tenir en un seul fichier (« Show.S02.mkv »)
            video, present = chemin, f"{os.path.splitext(chemin)[0]}.nfo"
        if present and os.path.isfile(present):
            return Uploader.encode_utf8(present)
        if not video:
            return None
        with tempfile.TemporaryDirectory(prefix="nfo-") as provisoire:
            ecrit = os.path.join(provisoire, "release.nfo")
            return Uploader.encode_utf8(ecrit) if Video.generate_nfo_file(MediaFile(video), ecrit) else None
    except (Exception, SystemExit):     # facultatif
        return None
