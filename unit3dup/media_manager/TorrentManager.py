# -*- coding: utf-8 -*-

import argparse

import requests

from unit3dup.media_manager.VideoManager import VideoManager
from unit3dup.media_manager.GameManager import GameManager
from unit3dup.media_manager.DocuManager import DocuManager
from unit3dup.media_manager import remise
from unit3dup.media_manager.lot import Lot

from unit3dup import config_settings
from unit3dup.media import Media

from common.bittorrent import BittorrentData
from common.resultat import Resultat
from common.constants import my_language
from common.utility import System

from view import custom_console


class TorrentManager:
    def __init__(self, cli: argparse.Namespace, tracker_archive: str, resultats: list | None = None):

        self.preferred_lang = my_language(config_settings.user_preferences.PREFERRED_LANG)
        self.tracker_archive = tracker_archive
        self.videos: list[Media] = []
        self.games: list[Media] = []
        self.doc: list[Media] = []
        self.cli = cli
        self.lot = Lot(cli, resultats)
        self.fast_load = config_settings.user_preferences.FAST_LOAD
        if self.fast_load < 1 or self.fast_load > 150:
            # full list
            self.fast_load = None


    def process(self, contents: list) -> None:
        """
        Send content to each selected tracker with the trackers_name_list.
        trackers_name_list can be a list of tracker names or the current tracker for the upload process

        Args:
            contents: torrent contents
        Returns:
            NOne
        """
        # // Build a GAME list
        self.games = [
            content for content in contents if content.category == System.category_list.get(System.GAME)
        ]

        if self.games:
            if 'no_key' in config_settings.tracker_config.IGDB_CLIENT_ID:
                custom_console.bot_warning_log("Skipping game upload, no IGDB credentials provided")
                for content in self.games:
                    self.lot.ajouter(content, Resultat.IGNORE, "identifiants IGDB absents")
                self.games = []

        # // Build a VIDEO list
        self.videos = [
            content
            for content in contents
            if content.category in {System.category_list.get(System.MOVIE), System.category_list.get(System.TV_SHOW)}
        ]


        # // Build a Doc list
        self.doc = [
            content for content in contents if content.category == System.category_list.get(System.DOCUMENTARY)
        ]

    def run(self, trackers_name_list: list) -> list[BittorrentData]:
        """

        Args:
            trackers_name_list: list of tracker names to update the torrent file ( -cross or -tracker)
        Returns:

        """

        all_results: list[BittorrentData] = []

        for selected_tracker in trackers_name_list:
            # Build the torrent file and upload each GAME to the tracker
            if self.games:
                game_manager = GameManager(contents=self.games[:self.fast_load],
                                           cli=self.cli, lot=self.lot)
                all_results.extend(game_manager.process(selected_tracker=selected_tracker,
                                                        tracker_name_list=trackers_name_list,
                                                        tracker_archive=self.tracker_archive))

            # Build the torrent file and upload each VIDEO to the trackers
            if self.videos:
                video_manager = VideoManager(contents=self.videos[:self.fast_load],
                                             cli=self.cli, lot=self.lot)
                all_results.extend(video_manager.process(selected_tracker=selected_tracker,
                                                         tracker_name_list=trackers_name_list,
                                                         tracker_archive=self.tracker_archive))

            # Build the torrent file and upload each DOC to the tracker
            if self.doc and not self.cli.reseed:
                docu_manager = DocuManager(contents=self.doc[:self.fast_load],
                                           cli=self.cli, lot=self.lot)
                all_results.extend(docu_manager.process(selected_tracker=selected_tracker,
                                                        tracker_name_list=trackers_name_list,
                                                        tracker_archive=self.tracker_archive))

            # Chaque release a déjà été mise en seed juste après son envoi
            if not (self.cli.noseed or self.cli.noup):
                custom_console.bot_log(f"Tracker '{selected_tracker}' Done.")
                custom_console.rule()

        return all_results

    custom_console.bot_log(f"Done.")
    custom_console.rule()

    def reseed(self, trackers_name_list: list) -> None:
        """Remet en seed les vidéos dont le tracker a la release (voir ``remise.py``)."""
        for content in [*self.games, *self.doc]:
            self.lot.ajouter(content, Resultat.IGNORE, "-reseed : films et séries seulement")
        for selected_tracker in trackers_name_list:
            remise.reseed(self.lot, self.videos, selected_tracker)
