# -*- coding: utf-8 -*-
import os
import guessit
import argparse
import requests

from common.utility import ManageTitles, System
from common.trackers.trackers import TRACKData
from common.constants import my_language
from common.resultat import ArretUtilisateur, envoi_automatique
from common import title

from view import custom_console

from unit3dup.media_manager.MediaInfoManager import MediaInfoManager
from unit3dup.torrent import Torrent
from unit3dup import comparaison, config_settings, titres
from unit3dup.media import Media
from unit3dup.release_normalizer import series_folder_name, unaccent_integrale



class CompareTitles:

    def __init__(self, tracker_file: guessit, content_file: guessit):
        self.content_screen_size = 0
        self.tracker_screen_size = 0
        self.tracker_file = tracker_file
        self.content_file = content_file
        self.tracker_date = tracker_file.guessit_year
        self.content_date = content_file.guessit_year
        self.ratio = ManageTitles.fuzzyit(
            content_file.guessit_title, tracker_file.guessit_title
        )

    def same_season(self) -> bool:

        # Compare season and episode only if it is a serie
        # Return true if they have at least the same season and episode otherwise false
        if self.content_file.guessit_season is not None and self.tracker_file.guessit_season is not None:
            same_season = self.content_file.guessit_season == self.tracker_file.guessit_season
            same_episode = self.content_file.guessit_episode == self.tracker_file.guessit_episode
            return same_season and same_episode
        else:
            # always return true if it's a movie
            return True


    def meme_titre(self) -> bool:
        # only test the year if both have it
        if self.content_file.guessit_year and self.tracker_file.guessit_year:
            same_year = self.content_file.guessit_year == self.tracker_file.guessit_year
        else:
            # bypass year test
            same_year = True
        return self.ratio > 95 and same_year

    def process(self) -> bool:
        """
        Return True if they have the same year,seasons,title
        Returns: boolean
        """
        return self.meme_titre() and self.same_season()



class Duplicate:

    def __init__(self, content: Media, tracker_name: str,  cli: argparse.Namespace,
                 taille: tuple | None = None):

        # User content from the scan process
        self.content: Media = content

        # Get the user Cli
        self.cli = cli

        # Class to get info about a torrent
        self.torrent_info = Torrent(tracker_name=tracker_name)

        # Load the constant tracker
        tracker_data = TRACKData.load_from_module(tracker_name=tracker_name)

        # Resolutions
        self.resolutions = tracker_data.resolution

        # Category Movie
        self.movie_category = tracker_data.category.get("movie")

        # Category TvShow
        self.serie_category = tracker_data.category.get("tv")

        # Category Game
        self.game_category = tracker_data.category.get("game")

        # Category Doc
        self.docu_category = tracker_data.category.get("edicola")

        # Category that comes for the User's media
        self.category = content.category

        # the user torrent title
        self.guess_filename = title.Guessit(self.content.display_name)

        # convert the user preferred language to iso
        self.preferred_lang = my_language(config_settings.user_preferences.PREFERRED_LANG)

        # Size of the user's content
        # ``taille`` : déjà lue par l'appelant (le dashboard, hors de sa boucle)
        self.content_size, self.size_unit = taille or System.get_size(content.torrent_path)

        # Lecture guessit des noms (le dashboard passe la sienne, gardée en mémoire)
        self.lecture = comparaison._deviner
        self.video = ()     # pas encore lue ; None : pas une vidéo seule
        self._fiche = None
        self.dossier_serie = ()     # pas encore lu ; sinon le dossier parent de « Saison 1 », ou None
        self._titre = None
        self.souffler = lambda: None    # le dashboard rend la main entre deux releases

        # Determine how much differs from the user's media size
        self.size_threshold = config_settings.user_preferences.SIZE_TH

        # title chosen by the user mainly for seasons without a title
        self.query = title.Guessit(self.cli.notitle) if self.cli.notitle else self.guess_filename

        # Final result
        self.flag_already = False

        # For printing output
        self.TMDB_ID_WIDTH = 6
        self.IGDB_ID_WIDTH = 6
        self.SIZE_WIDTH = 4
        self.NAME_WIDTH = 30
        self.RESOLUTION_WIDTH = 5
        self.INFO_HASH_WIDTH = 40
        self.DELTA_SIZE_WIDTH = 2

    def process(self):
        if self.category not in {'movie', 'tv'}:
            keyword = unaccent_integrale(self.query.guessit_title)
            return self.search(torrent=self.torrent_info.search(keyword))
        return self.search({"data": self.chercher(
            lambda mots: self.torrent_info.search(mots).get("data") or [])})

    def titre(self) -> titres.Titre:
        """Le titre local : celui de l'utilisateur (-notitle), sinon du disque, sinon du dossier de la série."""
        if self._titre is None:
            def lire(nom):
                return titres.lire(nom or "", self.fiche().genre, self.lecture)

            disque = lire(self.fiche().nom)
            if self.cli.notitle:
                self._titre = titres.completer(lire(self.cli.notitle), disque)
            elif disque.entiers:
                self._titre = disque
            else:
                if self.dossier_serie == ():
                    prefs = config_settings.user_preferences
                    self.dossier_serie = series_folder_name(self.content.torrent_path, [
                        getattr(prefs, "WATCHER_PATH", None), getattr(prefs, "DESTINATION_PATH", None),
                        getattr(self.cli, "scan", None),
                        *self._dossiers_source()])
                self._titre = lire(self.dossier_serie)
        return self._titre

    def chercher(self, demander, **options) -> list:
        """Releases du tracker à juger ; ``demander(mots)`` rend une page de 100 au plus.

        Les mots larges d'abord. Ensuite, si la page est pleine ou ne donne aucun doublon, une seule
        autre recherche : le titre tel qu'écrit, ou celui de guessit s'il est plus large. Une panne de la seconde recherche remonte comme celle de la première."""
        mots = titres.mots_cherches(self.titre()) or (
            unaccent_integrale(self.query.guessit_title).replace("-", " "),)
        lignes = list(demander(mots[0]))

        def juge(ligne):
            self.souffler()
            return self.juger(ligne, **options)

        autre = mots[1] if len(mots) > 1 else ""
        if len(lignes) < 100:
            devine = self.lecture(self.cli.notitle or self.fiche().nom).get("title")
            if self.titre().entiers and isinstance(devine, str) and titres.plus_large(devine, mots[0]):
                autre = devine.replace("-", " ")
        if autre and (len(lignes) >= 100 or not any(juge(ligne) for ligne in lignes)):
            vus = {ligne.get("id") for ligne in lignes if isinstance(ligne, dict)} - {None}
            lignes += [ligne for ligne in demander(autre)
                       if not (isinstance(ligne, dict) and ligne.get("id") in vus)]
        return lignes

    def search(self, torrent: requests) -> bool:
        # Compare and return a result
        # Releases que le tableau montrait quand l'utilisateur a confirmé l'envoi
        confirmees = set(filter(None, os.environ.get("U3D_DOUBLONS_CONFIRMES", "").split(",")))
        for t_data in torrent.get("data") or []:
            if isinstance(t_data, dict) and str(t_data.get("id")) in confirmees:
                continue
            # if a result is found, ask the user or autoskip
            if self._process_tracker_data(t_data):
                if not config_settings.user_preferences.SKIP_DUPLICATE:
                    return self.user_choose()
                else:
                    # if skip_duplicate is on -> autoskip user choose
                    return True
        return False


    @staticmethod
    def user_choose() -> bool:
        if envoi_automatique():     # personne pour choisir : doublon, rien ne part
            return True
        try:
            while True:
                custom_console.bot_question_log(
                    "\nPress (C) to continue, (S) to SKIP.. (Q) Quit - "
                )
                user_answer = input()
                # Exit
                if "q" == user_answer.lower():
                    raise ArretUtilisateur()

                # Choice to continue
                if "c" == user_answer.lower():
                    return False
                # Skip this media
                if "s" == user_answer.lower():
                    return True
        except KeyboardInterrupt:
            custom_console.bot_error_log("\nOperation cancelled. Bye !")
            raise ArretUtilisateur() from None


    def _calculate_threshold(self, size: int) -> int:
        # Size in GB
        # Skip duplicate check if the size is out of the threshold

        size = round(size / (1024 ** 3), 2) if self.size_unit == 'GB' else round(size / (1024 ** 2), 2)
        return round(abs(self.content_size - size) / max(self.content_size, size) * 100,2)


    def _print_output(self, value: dict, delta_size: int, size_th: int):

        name = value["name"]
        resolution = str(value.get("resolution", "[n/a]") or "")
        size = comparaison.nombre(value.get("size"))
        # Convert to GB
        size = round(size / (1024 ** 3), 2)
        tmdb_id = str(value.get("tmdb_id") or 0)
        igdb_id = str(value.get("igdb_id") or 0)

        if self.category != self.game_category:
            mediainfo_manager = MediaInfoManager(media_info_output=value)
            languages = mediainfo_manager.languages.upper()
        else:
            languages = "[n/a]"

        formatted_tmdb_id = f"{tmdb_id:>{self.TMDB_ID_WIDTH}}"
        formatted_size = f"{size:>{self.SIZE_WIDTH}.2f} GB"
        formatted_name = f"{name:<{self.NAME_WIDTH}}"
        formatted_resolution = f"{resolution:<{self.RESOLUTION_WIDTH}}" if resolution else ''
        formatted_size_th = f"{delta_size:<{self.DELTA_SIZE_WIDTH}}"
        output = 'not available'

        if self.category in {'movie', 'tv'}:
            output = (
                f"Tracker - size: '{formatted_size}' "
                f"delta={formatted_size_th}% - "
                f"{formatted_name} "
                f"{formatted_resolution} "
                f"{languages}' - "
                f"TMDB-ID {formatted_tmdb_id}"

            )

        if self.category in {'edicola'}:
            output = (
                f"Tracker - size: '{formatted_size}' "
                f"delta={formatted_size_th}% - "
                f"{formatted_name} "
            )

        if self.category in {'game'}:
            formatted_igdb_id = f"{igdb_id:>{self.IGDB_ID_WIDTH}}"
            output = (
                f"- IGDB-ID {formatted_igdb_id} - "
                f"{formatted_size} delta={formatted_size_th}% - "
                f"{formatted_name}"
            )

        custom_console.bot_log(f"Size_TH: {size_th}%")
        custom_console.bot_log(f"Your file - size: '{self.content_size} GB' - "
                              f"'{self.content.display_name}' - ")


        custom_console.bot_log(output)

    def fiche(self) -> comparaison.Fiche:
        """La release locale, lue une seule fois."""
        if self._fiche is None:
            taille = self.content_size if self.size_unit == 'GB' else self.content_size / 1024
            # Le nom sur le disque : celui de l'envoi perd « Part1 » ou « INTEGRALE »
            self._fiche = comparaison.fiche(
                os.path.basename(self.content.torrent_path),
                genre="serie" if self.category == "tv" else "film",
                saison=self.query.guessit_season, episode=self.query.guessit_episode,
                taille=taille, lecture=self.lecture,
                video=(comparaison.video_locale(self.content.torrent_path)
                       if self.video == () else self.video))
        return self._fiche

    def juger(self, data_from_the_tracker, skip_th: float = 0.0, titre=title.Guessit):
        """``(release, verdict)`` si cette release du tracker fait doublon, sinon None."""
        if not comparaison.lisible(data_from_the_tracker):
            return None
        attributes = data_from_the_tracker['attributes']
        # Même nom ou même fichier : les titres ne sont pas comparés
        sur = (comparaison._meme_nom(self.fiche().nom, attributes['name'])
               or bool(self.fiche().video) and self.fiche().video == comparaison._seule_video(attributes.get("files")))
        proximite = titres.MEME if sur else self._comparer_titres(attributes, titre)
        if proximite == titres.AUTRE:
            return None
        release = comparaison.release_gemini(
            data_from_the_tracker.get('id'), attributes, lecture=self.lecture)
        verdict = comparaison.comparer(
            self.fiche(),
            comparaison.fiche_release(release, lecture=self.lecture),
            config_settings.user_preferences.SIZE_TH, skip_th)
        if proximite == titres.DOUTE and verdict.niveau == "certain":
            verdict = verdict._replace(niveau="peut_etre", raison="titre_incertain", seuil=None)
        return None if verdict.niveau == "non" else (release, verdict)

    @staticmethod
    def _numero_tmdb() -> str:
        return os.environ.get("U3D_TMDB_ID", "").strip()

    @staticmethod
    def _dossiers_source() -> list:
        return os.environ.get("U3D_SOURCE_FOLDERS", "").split(os.pathsep)

    def _comparer_titres(self, attributes: dict, titre) -> str:
        distant = titres.lire(attributes['name'], self.fiche().genre, self.lecture)
        # Même numéro TMDB (donné par le dashboard) : seuls deux numéros de suite différents comptent
        numero = self._numero_tmdb()
        meme_oeuvre = numero.isdigit() and int(numero) > 0 and str(attributes.get('tmdb_id')) == numero
        if meme_oeuvre:
            return titres.AUTRE if titres.numeros_opposes(self.titre(), distant) else titres.MEME
        local = self.titre()
        verdict = titres.comparer_titres(local, distant) if local.entiers else titres.AUTRE
        if verdict != titres.AUTRE or local.entiers and not titres.mots_seuls(local, distant):
            return verdict
        # Filet : un tag inconnu pris pour le titre, que guessit a su écarter. « p » : reste de
        # « 1080p », pas un titre. Sans titre local (« Saison 1 » seul), la comparaison d'avant
        meme = (not local.entiers or len(self.query.guessit_title) > 1) and CompareTitles(
            tracker_file=titre(attributes['name']), content_file=self.query).meme_titre()
        if not meme:
            return titres.AUTRE
        return titres.DOUTE if local.entiers else titres.MEME

    def _process_tracker_data(self, data_from_the_tracker) -> bool:
        if not comparaison.lisible(data_from_the_tracker):
            return False
        attributes = data_from_the_tracker['attributes']

        if self.category in {'movie', 'tv'}:
            trouve = self.juger(data_from_the_tracker)
            if not trouve:
                return False
            delta_size = trouve[1].delta
        else:
            # Jeux, documents : titre et taille seulement
            if not CompareTitles(tracker_file=title.Guessit(attributes['name']),
                                 content_file=self.query).process():
                return False
            delta_size = self._calculate_threshold(size=comparaison.nombre(attributes.get("size")))
            if delta_size > config_settings.user_preferences.SIZE_TH:
                return False

        self._print_output(value=attributes, delta_size=delta_size,
                           size_th=config_settings.user_preferences.SIZE_TH)
        return True
