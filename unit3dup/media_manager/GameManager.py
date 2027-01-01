# -*- coding: utf-8 -*-
import argparse
import os

from common.external_services.igdb.client import IGDBClient
from common.bittorrent import BittorrentData
from common.resultat import ArretUtilisateur, Resultat

from unit3dup.media_manager.common import UserContent
from unit3dup.media_manager.lot import Lot, description, reouvrir_stdin
from unit3dup.upload import UploadBot
from unit3dup import config_settings
from unit3dup.media import Media

from rich.markup import escape

from view import custom_console

class GameManager:

    def __init__(self, contents: list["Media"], cli: argparse.Namespace, lot: Lot | None = None):
        """
        Initialize the GameManager with the given contents

        Args:
            contents (list): List of content media objects
            cli (argparse.Namespace): user flag Command line
        """
        self.contents: list[Media] = contents
        self.cli: argparse = cli
        self.lot = lot or Lot(cli)
        self.igdb = IGDBClient()

    def process(self, selected_tracker: str, tracker_name_list: list,  tracker_archive: str) -> list[BittorrentData]:
        """
        Process the game contents to filter duplicates and create torrents

        Returns:
            list: List of Bittorrent objects created for each content
        """

        try:
            login = self.igdb.connect()
        except ArretUtilisateur:
            raise
        except (Exception, SystemExit) as exc:
            reouvrir_stdin()
            custom_console.bot_error_log(escape(f"IGDB : {description(exc)}"))
            login = False
        if not login:
            # Les jeux sont en erreur ; le reste du lot continue
            return [self.lot.ajouter(content, Resultat.ERREUR, "IGDB ne répond pas")
                    for content in self.contents]

        # -multi : no announce_list . One announce for multi tracker
        if self.cli.mt:
            tracker_name_list = [selected_tracker.upper()]

        if self.cli.upload:
            custom_console.bot_error_log("Game upload works only with the '-f' flag.You need to specify a folder name.")
            return [self.lot.ajouter(content, Resultat.IGNORE, "les jeux demandent -f") for content in self.contents]

        return self.lot.traiter(
            self.contents,
            lambda release: self._traiter(release, selected_tracker, tracker_name_list),
            selected_tracker,
            tracker_archive,
        )

    def _traiter(self, release: BittorrentData, selected_tracker: str, tracker_name_list: list) -> None:
        content = release.content
        torrent_filepath = release.archive_path

        # Filter contents based on existing torrents or duplicates
        if self.cli.watcher:
            if os.path.exists(content.torrent_path):
                custom_console.bot_log(f"Watcher Active.. skip the old upload '{content.file_name}'")
            release.resultat, release.detail = Resultat.IGNORE, "ignorée en mode watcher"
            return

        release.torrent_response = UserContent.torrent(content=content, tracker_name_list=tracker_name_list,
                                                       selected_tracker=selected_tracker, this_path=torrent_filepath)

        # Skip if it is a duplicate
        if ((self.cli.duplicate or config_settings.user_preferences.DUPLICATE_ON)
                and UserContent.is_duplicate(content=content, tracker_name=selected_tracker, cli=self.cli)):
            release.resultat = Resultat.DOUBLON
            return

        # Search for the game on IGDB using the content's title and platform tags
        game_data_results = self.igdb.game(content=content)
        # print the title will be shown on the torrent page
        custom_console.bot_log(f"'DISPLAYNAME'...{{{content.display_name}}}\n")

        # Skip the upload if there is no valid IGDB
        if not game_data_results:
            release.resultat, release.detail = Resultat.IGNORE, "IGDB absent"
            return

        # Tracker instance
        unit3d_up = UploadBot(content=content, tracker_name=selected_tracker, cli = self.cli)

        # Get the data
        unit3d_up.data_game(igdb=game_data_results)

        # Don't upload if -noup is set to True
        if self.cli.noup:
            custom_console.bot_warning_log(f"No Upload active. Done.")
            release.resultat, release.detail, release.voulu = Resultat.IGNORE, "-noup", True
            return

        # Send to the tracker
        unit3d_up.send(release, nfo_path=content.game_nfo)
