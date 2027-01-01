# -*- coding: utf-8 -*-

from pathlib import Path
import argparse
import os
import shutil
import time

import requests
from rich.markup import escape

from unit3dup import completude, config_settings
from unit3dup.media import Media
from unit3dup.media_manager.ContentManager import ContentManager
from unit3dup.media_manager.TorrentManager import TorrentManager
from unit3dup.media_manager.lot import description, reouvrir_stdin

from common import stabilite
from common.dossiers import REFUS, chemin_regle, refus_watcher
from common.torrent_clients import _qbittorrent_api_client
from common.utility import ManageTitles
from common.resultat import ArretUtilisateur, Resultat, masquer

from view import custom_console


REPOS_SAISON = 86_400   # secondes avant de redemander à TMDB si un pack est complet
REPOS_PANNE = 300       # et s'il n'a pas répondu


class Bot:
    """
    A Bot class that manages media files, including processing, torrent management, TMDB

    Methods:
        run(): Starts the media processing and torrent handling tasks
        watcher(duration: int, watcher_path: str): Monitors a folder for changes and processes files
    """

    # Bot Manager
    def __init__(self, path: str, cli: argparse.Namespace, trackers_name_list: list, mode="man",
                 torrent_archive_path = None):
        """
        Initializes the Bot instance with path, command-line interface object, and mode

        Args:
            path (str): The path to the directory or file to be managed
            cli (argparse.Namespace): The command-line arguments object
            mode (str): The mode of operation, default is 'man'
        """
        self.trackers_name_list = trackers_name_list
        self.torrent_archive_path = torrent_archive_path
        self.content_manager = None
        self.path = path.strip()
        self.cli = cli
        self.mode = mode
        self.resultats = []  # un BittorrentData par release traitée


    def contents(self) -> bool | list[Media]:
        """
        Start the process of analyzing and processing media files
        This method retrieves media files
        """
        custom_console.panel_message("Analyzing your media files... Please wait")

        if not os.path.exists(self.path):
            custom_console.bot_error_log("Path doesn't exist")
            return False

        # Get a Files list with basic attributes and create a content object for each
        self.content_manager: ContentManager = ContentManager(path=self.path, mode=self.mode, cli=self.cli)
        contents = self.content_manager.process()

        # -u requires a single file
        if not contents:
            custom_console.bot_error_log("There are no Media to process")
            return False

        # we got a handled exception
        if contents is None:
            exit(1)

        # -f requires at least one file
        if not contents:
            custom_console.bot_error_log(f"There are no Files to process. Try using -scan")
            exit(1)

        # Print the list of files being processed
        custom_console.bot_process_table_log(contents)

        return contents


    def run(self) -> bool:
        """
        processes the files using the TorrentManager
        """

        # Get the user content
        contents = self.contents()
        if not contents:
            return False

        # Instance a new run
        torrent_manager = TorrentManager(cli=self.cli, tracker_archive=self.torrent_archive_path,
                                         resultats=self.resultats)
        # Process the torrents content (files)
        torrent_manager.process(contents=contents)

        # We want to reseed
        if self.cli.reseed:
            torrent_manager.reseed(trackers_name_list=self.trackers_name_list)
            return True
        else:
            # otherwise run the torrents creations and the upload process
            torrent_manager.run(trackers_name_list=self.trackers_name_list)

        if self.cli.noup:
            return False

        return self._uploads_succeeded(self.resultats)


    def watcher(self, duration: int, watcher_path: str,  destination_path: str)-> bool:
        """
        Monitors the watcher path for new files/folders, uploads them one-by-one,
        then moves successfully processed items to the destination folder.

        Args:
            duration (int): The time duration in seconds for the watchdog to wait before checking again
            watcher_path (str): The path to the folder being monitored for new files
            destination_path: Where to move items AFTER a successful upload
        """
        try:
            # Avant tout envoi : des dossiers qui se recouvrent font reprendre les releases sans fin
            refus = refus_watcher(watcher_path, destination_path)
            if refus:
                custom_console.bot_error_log(f"[Watcher] Refusé ({refus}) : {REFUS[refus]}\n")
                return False
            watcher_path = str(chemin_regle(watcher_path))
            destination_path = str(chemin_regle(destination_path))

            a_confirmer = set()     # laissées sur place, sans les reprendre à chaque cycle
            suivi = stabilite.Suivi(stabilite.ATTENTE)
            seulement = None        # passage avancé : seules ces entrées, pas prêtes au précédent
            prochain = 0.0          # prochain passage complet
            saisons = {}            # pack déjà vu : (empreinte, à revoir après, complet)

            # Watchdog loop
            while True:
                # Traiter immédiatement les fichiers au démarrage et à chaque cycle
                watcher_root = Path(watcher_path)
                done_root = Path(destination_path)
                done_root.mkdir(parents=True, exist_ok=True)
                attendues = []

                # Skip if there are no files in the watcher folder
                if not os.listdir(watcher_path):
                    custom_console.bot_log("The are no files in the Watcher folder\n")
                else:
                    # Process top-level entries one-by-one to avoid moving everything at once.
                    entries = sorted(
                        [p for p in watcher_root.iterdir() if p.name and not p.name.startswith(".")],
                        key=lambda p: p.name.lower(),
                    )

                    suivi.garder(map(str, entries))
                    incomplets = None
                    for src in entries:
                        if (not src.exists() or src in a_confirmer
                                or seulement is not None and src not in seulement):
                            continue

                        lu = stabilite.lire(str(src))
                        raison = suivi.observer(str(src), lu)
                        if raison is None:
                            if incomplets is None:
                                incomplets = self._telechargements_incomplets()
                            if stabilite.en_telechargement(str(src), lu[0], incomplets):
                                raison = stabilite.TELECHARGEMENT
                        if raison:
                            # Ni un échec ni un refus : revue au prochain passage
                            if raison == stabilite.COPIE:
                                attendues.append(src)
                            self._pas_prise(raison, stabilite.RAISONS[raison], src)
                            continue
                        vue = saisons.get(src)
                        connue = vue and vue[0] == lu[0] and time.monotonic() < vue[1]
                        if connue and not vue[2]:
                            continue
                        verdict = None if connue else self._saison_retenue(str(src))
                        if not verdict:
                            saisons[src] = vue if connue else (
                                lu[0], time.monotonic() + REPOS_SAISON, True)
                        else:
                            attente = REPOS_PANNE if verdict.get("panne") else REPOS_SAISON
                            saisons[src] = lu[0], time.monotonic() + attente, False
                            compte = f" {verdict['n']}/{verdict['sur']}" if "n" in verdict else ""
                            self._pas_prise(verdict["raison"] + compte, completude.texte(verdict), src)
                            continue

                        # Upload this single item (folder or file)
                        mode = "folder" if src.is_dir() else "man"
                        custom_console.bot_log(f"\n[Watcher] Processing -> {src}")

                        single_bot = Bot(
                            path=str(src),
                            cli=self.cli,
                            trackers_name_list=self.trackers_name_list,
                            mode=mode,
                            torrent_archive_path=self.torrent_archive_path,
                        )

                        try:
                            ok = single_bot.run()
                        except ArretUtilisateur:
                            raise
                        except (Exception, SystemExit) as exc:
                            # Une erreur ne doit pas tuer la boucle du watcher
                            reouvrir_stdin()
                            custom_console.bot_error_log(f"[Watcher] {escape(description(exc))}")
                            ok = False
                        if any(r.resultat is Resultat.A_CONFIRMER for r in single_bot.resultats):
                            a_confirmer.add(src)
                        if not ok:
                            custom_console.bot_warning_log(
                                f"[Watcher] Upload failed/skipped, leaving in place -> {src}"
                            )
                            continue

                        moved_to = self._move_to_destination(src=src, done_root=done_root)
                        if moved_to:
                            custom_console.bot_log(f"[Watcher] Moved to destination -> {moved_to}")
                            self._suivre_dans_qbittorrent(single_bot.resultats, src, moved_to)
                        else:
                            custom_console.bot_warning_log(
                                f"[Watcher] Upload succeeded but move failed, leaving in place -> {src}"
                            )
                
                # Nettoyer les fichiers .nfo isolés dans le dossier watcher après avoir traité tous les fichiers du cycle
                self._cleanup_orphaned_nfo_files(watcher_path)

                # Attendre avant le prochain cycle
                print()
                # Une release qui vient d'arriver n'attend pas tout l'intervalle
                if seulement is None:
                    prochain = time.perf_counter() + duration
                end_time = prochain
                bientot = time.perf_counter() + max(
                    (suivi.reste(str(src)) for src in attendues), default=0)
                seulement = None
                if attendues and bientot < end_time:
                    end_time, seulement = bientot, attendues
                # Counter
                while time.perf_counter() < end_time:
                    remaining_time = end_time - time.perf_counter()
                    custom_console.bot_counter_log(
                        f"WATCHDOG: {remaining_time:.1f} seconds Ctrl-c to Exit "
                    )
                    time.sleep(0.01)
                print()

        except KeyboardInterrupt:
            custom_console.bot_log("Exiting...")
        return True

    @staticmethod
    def _saison_retenue(chemin: str) -> dict | None:
        """Pourquoi ce pack ne part pas tout seul ; ``None`` : complet, ou pas un pack."""
        config = config_settings.tracker_config
        jeton, cle = (str(c or "").strip() for c in (config.TMDB_ACCESS_TOKEN, config.TMDB_APIKEY))
        entetes, params = {}, {}
        if jeton.lower() not in ("", "no_key"):
            entetes = {"Authorization": f"Bearer {jeton}"}
        else:
            params = {"api_key": cle}

        def demander(fiche: str, demande: dict) -> dict:
            try:
                reponse = requests.get(f"https://api.themoviedb.org/3/{fiche}", headers=entetes,
                                       params={**params, **demande}, timeout=10)
                if reponse.status_code == 404:
                    raise completude.Absent
                reponse.raise_for_status()
                return reponse.json()
            except (requests.RequestException, ValueError):
                raise completude.Panne from None

        try:
            return completude.verifier(completude.lire_pack(chemin), demander)
        except Exception as exc:        # disque illisible, réponse inattendue : dans le doute, non
            custom_console.bot_warning_log(f"[Watcher] Saison illisible : {type(exc).__name__}")
            return {"raison": completude.A_VERIFIER}

    @staticmethod
    def _pas_prise(code: str, texte: str, src: Path) -> None:
        """Sur une seule ligne, même longue : le dashboard y lit la raison."""
        custom_console.print(escape(masquer(f"[Watcher] Pas encore prête ({code}) : {texte} -> {src}")),
                             soft_wrap=True, highlight=False)

    @staticmethod
    def _telechargements_incomplets() -> set:
        """Ce que qBittorrent n'a pas fini ; vide sans réponse, l'envoi n'attend pas."""
        if (config_settings.torrent_client_config.TORRENT_CLIENT or "").lower() != "qbittorrent":
            return set()
        try:
            client = _qbittorrent_api_client()
            client.auth_log_in()
            return stabilite.noms_incomplets(client.torrents_info())
        except Exception:
            return set()

    @staticmethod
    def _uploads_succeeded(results) -> bool:
        """Toutes les releases sont en seed (ou -noseed demandé)."""
        if not results:
            return False

        return all(result.resultat is Resultat.EN_SEED or result.voulu for result in results)

    @staticmethod
    def _next_available_destination(target: Path) -> Path:
        if not target.exists():
            return target

        counter = 1
        while True:
            candidate = target.with_name(f"{target.name}_{counter}")
            if not candidate.exists():
                return candidate
            counter += 1

    def _move_to_destination(self, src: Path, done_root: Path) -> Path | None:
        target = self._next_available_destination(done_root / src.name)

        try:
            shutil.move(str(src), str(target))
            return target
        except Exception as exc:
            custom_console.bot_warning_log(f"[Watcher] Failed to move '{src}' -> '{target}': {exc}")
            return None

    @staticmethod
    def _suivre_dans_qbittorrent(resultats, src: Path, arrivee: Path) -> None:
        """Dit à qBittorrent où est passée la release, une fois qu'elle est déplacée."""
        empreintes = [r.info_hash for r in resultats if r.info_hash]
        if not empreintes or (config_settings.torrent_client_config.TORRENT_CLIENT or "").lower() != "qbittorrent":
            return
        if arrivee.name != src.name:
            custom_console.bot_warning_log(
                f"[Watcher] Renommée à l'arrivée : à indiquer soi-même dans qBittorrent -> {arrivee}")
            return
        try:
            client = _qbittorrent_api_client()
            client.auth_log_in()
            vus = {str(t.save_path or "").rstrip("/") for t in client.torrents_info(torrent_hashes=empreintes)}
            if vus != {str(src.parent).rstrip("/")}:
                # Le client nomme autrement ce dossier (autre conteneur, autre machine) : le chemin
                # d'arrivée tel qu'on le voit ici pourrait n'être chez lui qu'un dossier vide
                custom_console.bot_warning_log(
                    f"[Watcher] qBittorrent ne voit pas les fichiers sous le même chemin : "
                    f"nouvel emplacement à indiquer soi-même -> {arrivee}")
                return
            client.torrents_set_location(location=str(arrivee.parent), torrent_hashes=empreintes)
        except Exception as exc:
            custom_console.bot_warning_log(
                f"[Watcher] qBittorrent n'a pas pris le nouvel emplacement ({type(exc).__name__}) -> {arrivee}")

    def _cleanup_orphaned_nfo_files(self, watcher_path: str) -> None:
        """
        Supprime uniquement les fichiers .nfo isolés à la RACINE du dossier watcher.
        Ces fichiers sont ceux générés par le script lors de l'upload.
        NE supprime PAS les fichiers .nfo dans les sous-dossiers (ceux qui étaient là avant).
        """
        try:
            if not os.path.exists(watcher_path) or not os.path.isdir(watcher_path):
                return
            
            # Vérifier UNIQUEMENT à la racine du watcher_path, pas récursivement
            files = os.listdir(watcher_path)
            
            # Chercher les fichiers .nfo à la racine
            nfo_files = [f for f in files if f.lower().endswith('.nfo') and os.path.isfile(os.path.join(watcher_path, f))]
            
            if not nfo_files:
                return
            
            # Vérifier s'il y a des fichiers vidéo à la racine
            video_files = [f for f in files if ManageTitles.filter_ext(f) and os.path.isfile(os.path.join(watcher_path, f))]
            
            # Si pas de fichiers vidéo à la racine mais des fichiers .nfo, supprimer les .nfo
            # (ce sont ceux générés par le script)
            if not video_files and nfo_files:
                for nfo_file in nfo_files:
                    nfo_path = os.path.join(watcher_path, nfo_file)
                    try:
                        os.remove(nfo_path)
                        custom_console.bot_log(
                            f"[Watcher] Deleted orphaned NFO file at root: {nfo_path}"
                        )
                    except Exception as e:
                        custom_console.bot_warning_log(
                            f"[Watcher] Failed to delete orphaned NFO '{nfo_path}': {e}"
                        )
        
        except Exception as e:
            custom_console.bot_warning_log(f"[Watcher] Error cleaning up orphaned NFO files: {e}")
