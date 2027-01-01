# -*- coding: utf-8 -*-

import os
import argparse
from common.utility import System
from common.settings import Load

class CommandLine:
    """
    Class to handle user input from the command line
    """

    def __init__(self):

        config = Load().load_config()

        parser = argparse.ArgumentParser(
            description="Manage torrents, uploads, and config checks.",
            allow_abbrev=False,     # une option retirée ne doit pas en devenir une autre
        )

        # Config files
        parser.add_argument(
            "-check", "--check", action="store_true", help="Check config"
        )

        # Main flags
        parser.add_argument("-u", "--upload", type=str, help="Upload path")
        parser.add_argument("-f", "--folder", type=str, help="Upload folder")
        parser.add_argument("-scan", "--scan", type=str, help="Scan folder")

        parser.add_argument("-verifier", "--verifier", type=str,
                            help="Revérifier un envoi incertain d'après sa fiche (aucun envoi)")
        parser.add_argument("-remettre", "--remettre", type=str,
                            help="Remettre en seed un torrent de l'Inventaire d'après sa fiche")
        parser.add_argument("-reseed", "--reseed", action="store_true",
                            help="Remettre en seed des releases déjà sur le tracker (qBittorrent seulement)")
        parser.add_argument("-gentitle", "--gentitle", action="store_true", help="")
        parser.add_argument("-watcher", "--watcher", nargs='*', default=None, help="Start watcher [watcher_path destination_path]")

        parser.add_argument("-notitle", "--notitle", type=str, help="")
        parser.add_argument("-tracker", "--tracker", type=str, default=config.tracker_config.MULTI_TRACKER[0],
                            help="Upload to single tracker")

        parser.add_argument("-mt", "--mt", action="store_true", help="")
        parser.add_argument('-force', nargs='?', const="movie", type=str, default=None)
        parser.add_argument("-noseed", "--noseed", action="store_true", help="No seeding after upload")
        parser.add_argument("-noup", "--noup", action="store_true", help="Torrent only. No upload")
        parser.add_argument("-duplicate", "--duplicate", action="store_true", help="Find duplicates")
        parser.add_argument("-personal", "--personal", action="store_true", help="Set to personal release")
        parser.add_argument("-confirm", "--confirm", action="store_true",
                            help="Demande une validation manuelle du release_name avant chaque upload")

        # Parsing the User cli
        self.args: parser = parser.parse_args()

        # Test user scan path
        self.is_dir = os.path.isdir(self.args.scan) if self.args.scan else None

        # Test the upload path. Expand path home_path with tilde
        if self.args.upload:
            self.args.upload = os.path.expanduser(self.args.upload)

        # Test -force flag
        if self.args.force:
            self.args.force = self.args.force[:10]
            if self.args.force.lower() not in [ System.category_list[System.MOVIE],
                                        System.category_list[System.GAME],
                                        System.category_list[System.TV_SHOW],
                                        System.category_list[System.DOCUMENTARY]]:
                self.args.force = None
                print("Invalid -force category")
                exit(1)
