# -*- coding: utf-8 -*-

import traceback

from common import journal
from common.torrent_clients import TransmissionClient, QbittorrentClient, RTorrentClient
from common.command import CommandLine
from common.resultat import (ArretUtilisateur, SORTIE_ECHEC, SORTIE_OK, code_de_sortie, masquer)
from common.settings import Load,DEFAULT_JSON_PATH

from unit3dup import pvtTracker
from unit3dup.bot import Bot
from unit3dup.media_manager import remise, verification
from unit3dup.media_manager.lot import Lot, description

from rich.markup import escape

from view import custom_console


def _envoyer(demandes: list, cli, trackers_name_list: list, tracker_archive: str) -> int:
    """Exécute les demandes -u, -f et -scan, puis rend le code de sortie du tout."""
    resultats, interrompu = [], False
    for path, mode in demandes:
        bot = Bot(path=path, cli=cli, mode=mode, trackers_name_list=trackers_name_list,
                  torrent_archive_path=tracker_archive)
        try:
            termine = bot.run()
            if cli.reseed and not termine:
                interrompu = True
        except (KeyboardInterrupt, ArretUtilisateur):
            interrompu = True
        except (Exception, SystemExit) as exc:
            interrompu = True
            custom_console.bot_error_log(escape(description(exc)))
        resultats.extend(bot.resultats)
        if interrompu:
            break

    # Récapitulatif : une ligne par release
    for release in resultats:
        nom = release.content.torrent_name
        etat = release.resultat.value if release.resultat else "non terminée"
        detail = f" — {masquer(release.detail)}" if release.detail else ""
        custom_console.bot_log(escape(f"[Bilan] {nom} : {etat}{detail}"))

    return code_de_sortie(resultats, interrompu)

def main():
    """
    Main function to handle the command line interface (CLI)
    """
    try:
        code = _executer()
    except SystemExit as exc:
        if exc.code not in (SORTIE_OK, None):
            journal.echec_avant_release(exc.code)
        raise
    except Exception as exc:
        # La trace d'une erreur requests contient l'URL, donc la clé : masquée
        custom_console.bot_error_log(escape(masquer("".join(traceback.format_exception(exc)))))
        code = SORTIE_ECHEC
    if code == SORTIE_ECHEC:
        journal.echec_avant_release(code)
    return code


def _executer():

    custom_console.welcome_message()
    custom_console.bot_question_log(f"Checking your configuration file.. \n")

    # Load user configuration data
    config = Load().load_config()
    custom_console.bot_log(f"[Configuration] '{DEFAULT_JSON_PATH}'")
    custom_console.bot_log(f"[*.torrent Archive] '{config.user_preferences.TORRENT_ARCHIVE_PATH}'")
    custom_console.bot_log(f"[Images,Tmdb cache] '{config.user_preferences.CACHE_PATH}'")
    custom_console.bot_log(f"[Watcher] '{config.user_preferences.WATCHER_PATH}'")
    custom_console.bot_log(f"[Watcher] '{config.user_preferences.WATCHER_DESTINATION_PATH}'")
    print()

    # /// Initialize command line interface
    cli = CommandLine()

    # Get the torrent archive path
    if config.user_preferences.TORRENT_ARCHIVE_PATH:
        tracker_archive = config.user_preferences.TORRENT_ARCHIVE_PATH
    else:
        tracker_archive = '.'

    # /// Load the list of the registered trackers
    if not config.tracker_config.MULTI_TRACKER:
        custom_console.bot_error_log(f"No tracker name provided. Please update your configuration file")
        exit(1)


    # Revérification seule, avant les tests d'accueil : ils quittent si le tracker ne répond pas
    if cli.args.verifier:
        lot = Lot(cli.args)
        verification.revoir(lot, cli.args.verifier)
        return code_de_sortie(lot.resultats)
    if cli.args.remettre:
        lot = Lot(cli.args)
        remise.remettre(lot, cli.args.remettre)
        return code_de_sortie(lot.resultats)

    # -reseed ajoute les torrents arrêtés puis les fait revérifier : qBittorrent seulement
    if cli.args.reseed and str(config.torrent_client_config.TORRENT_CLIENT or "").lower() != "qbittorrent":
        custom_console.bot_error_log("-reseed est réservé à qBittorrent (TORRENT_CLIENT)")
        exit(1)

    # /// Test the Trackers
    for tracker_data in config.tracker_config.MULTI_TRACKER:
        tracker = pvtTracker.Unit3d(tracker_name=tracker_data)
        if tracker.get_alive(alive=True, perPage=1):
            custom_console.bot_log(f"Tracker -> '{tracker_data.upper()}' Online")
        else:
            if cli.args.tracker == tracker_data:
                custom_console.bot_error_log(f"Your default tracker '{tracker_data}' is offline")
                exit(1)


    # Test both clients only if used
    if cli.args.noseed is False and cli.args.noup is False or cli.args.reseed is True:
        # /// Test the torrent clients
        if cli.args.scan or cli.args.upload or cli.args.folder or cli.args.watcher:

            if config.torrent_client_config.TORRENT_CLIENT.lower()=="qbittorrent":
                test_client_torrent = QbittorrentClient()
                if not test_client_torrent.connect():
                    exit(1)
            elif config.torrent_client_config.TORRENT_CLIENT.lower()=="transmission":
                test_client_torrent = TransmissionClient()
                if not test_client_torrent.connect():
                    exit(1)

            elif config.torrent_client_config.TORRENT_CLIENT.lower()=="rtorrent":
                test_client_torrent = RTorrentClient()
                if not test_client_torrent.connect():
                    exit(1)

            else:
                custom_console.bot_error_log(f"Unknown Torrent Client name '{config.torrent_client_config.TORRENT_CLIENT}'")
                custom_console.bot_error_log(f"You need to set a favorite 'torrent_client' in the config file")
                exit(1)


    # Check if the tracker name exists
    if cli.args.tracker and cli.args.tracker not in config.tracker_config.MULTI_TRACKER:
       custom_console.bot_error_log(f"Tracker '{cli.args.tracker}' not found. Please update your configuration file")
       exit(1)

    # Get default tracker
    tracker_name_list = [config.tracker_config.MULTI_TRACKER[0]]

    # Add a single announce if requested (disabled)
    if cli.args.tracker:
        tracker_name_list = [cli.args.tracker.upper()]

    # Send content to the multi_tracker list
    if cli.args.mt:
        tracker_name_list = config.tracker_config.MULTI_TRACKER

    # Manual upload (-u), folder (-f) and auto (-scan) modes
    demandes = []
    if cli.args.upload:
        demandes.append((cli.args.upload, "man"))
    if cli.args.folder:
        demandes.append((cli.args.folder, "folder"))
    if cli.args.scan:
        demandes.append((cli.args.scan, "auto"))
    code = _envoyer(demandes, cli.args, tracker_name_list, tracker_archive) if demandes else SORTIE_OK

    # Watcher
    if cli.args.watcher is not None:
        watcher_args = cli.args.watcher
        if watcher_args and len(watcher_args) >= 2:
            watcher_path = watcher_args[0]
            destination_path = watcher_args[1]
        else:
            watcher_path = config.user_preferences.WATCHER_PATH
            destination_path = config.user_preferences.WATCHER_DESTINATION_PATH

        bot = Bot(path='', cli=cli.args, mode="auto", trackers_name_list=tracker_name_list,
                torrent_archive_path=tracker_archive)
        if not bot.watcher(duration=config.user_preferences.WATCHER_INTERVAL, watcher_path=watcher_path,
                           destination_path=destination_path):
            code = SORTIE_ECHEC

    return code


if __name__ == "__main__":
    raise SystemExit(main())
