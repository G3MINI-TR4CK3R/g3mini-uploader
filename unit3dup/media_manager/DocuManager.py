# -*- coding: utf-8 -*-
import argparse
import os

from common.bittorrent import BittorrentData
from common.resultat import Resultat

from unit3dup.media_manager.common import UserContent
from unit3dup.media_manager.lot import Lot
from unit3dup.pvtDocu import PdfImages
from unit3dup.upload import UploadBot
from unit3dup import config_settings
from unit3dup.media import Media

from view import custom_console

class DocuManager:

    def __init__(self, contents: list[Media], cli: argparse.Namespace, lot: Lot | None = None):
        self._my_tmdb = None
        self.contents: list['Media'] = contents
        self.cli: argparse = cli
        self.lot = lot or Lot(cli)

    def process(self, selected_tracker: str, tracker_name_list: list, tracker_archive: str) -> list[BittorrentData]:

        # -multi : no announce_list . One announce for multi tracker
        if self.cli.mt:
            tracker_name_list = [selected_tracker.upper()]

        return self.lot.traiter(
            self.contents,
            lambda release: self._traiter(release, selected_tracker, tracker_name_list),
            selected_tracker,
            tracker_archive,
        )

    def _traiter(self, release: BittorrentData, selected_tracker: str, tracker_name_list: list) -> None:
        content = release.content
        torrent_filepath = release.archive_path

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

        # print the title will be shown on the torrent page
        custom_console.bot_log(f"'DISPLAYNAME'...{{{content.display_name}}}\n")

        # Don't upload if -noup is set to True
        if self.cli.noup:
            custom_console.bot_warning_log(f"No Upload active. Done.")
            release.resultat, release.detail, release.voulu = Resultat.IGNORE, "-noup", True
            return

        # Get the cover image
        docu_info = PdfImages(content.file_name)
        docu_info.build_info()

        # Tracker payload
        unit3d_up = UploadBot(content=content, tracker_name=selected_tracker, cli = self.cli)

        # Upload
        if unit3d_up.data_docu(document_info=docu_info) is None:
            release.resultat = Resultat.ERREUR
            release.detail = "type introuvable d'après le nom, rien n'est parti"
            custom_console.bot_error_log(release.detail)
            return

        # Get the data
        unit3d_up.send(release)
