# -*- coding: utf-8 -*-
import os
import shutil
import bencode2
import argparse
import requests
import torf
import tempfile
import time
from datetime import datetime

from common.torrent_clients import TransmissionClient, QbittorrentClient, RTorrentClient
from common.trackers.data import build_tracker_announces, download_torrent_from_url
from common.bittorrent import BittorrentData
from common.utility import ManageTitles
from common import config_settings
from unit3dup.pvtTorrent import Mytorrent
from unit3dup.duplicate import Duplicate
from unit3dup.media import Media

from view import custom_console

# Téléchargement du .torrent après l'envoi
ESSAIS_TORRENT = 3
PAUSE_TORRENT = 2  # secondes, multipliées par le numéro de l'essai
PAS_LE_MEME = "le .torrent du tracker ne correspond pas à celui envoyé"


class UserContent:
    """
    Manage user media Files
    """

    @staticmethod
    def is_preferred_language(content: Media) -> bool:
        """
           Compare preferred language with the audio language

           Args:
               content (Contents): The content object media

           Returns:
               return boolean
           """
        preferred_lang = config_settings.user_preferences.PREFERRED_LANG.upper()
        preferred_lang_to_iso = ManageTitles.convert_iso(preferred_lang)

        if not content.audio_languages:
            return True

        if preferred_lang == 'ALL':
            return True

        # If an audio lang exists in the preferred list
        if any(item in content.audio_languages for item in preferred_lang_to_iso):
            return True


        custom_console.bot_log(f"'{content.file_name}'")
        custom_console.bot_warning_log(
            "[UserContent] ** Your preferred lang is not in your media being uploaded, skipping ! **\n"
        )
        custom_console.rule()
        return False



    @staticmethod
    def _normalize_announce_list(announce_list: list) -> list[list[str]]:
        normalized: list[list[str]] = []
        for tier in announce_list:
            normalized.append([
                (url.decode() if isinstance(url, bytes) else str(url)).rstrip("/")
                for url in tier
            ])
        return normalized

    @staticmethod
    def _announces_match(torrent_data: dict, expected: list[list[str]]) -> bool:
        expected_norm = UserContent._normalize_announce_list(expected)
        if b"announce-list" in torrent_data:
            existing_norm = UserContent._normalize_announce_list(torrent_data[b"announce-list"])
            return existing_norm == expected_norm
        if b"announce" in torrent_data and expected_norm:
            existing = torrent_data[b"announce"]
            if isinstance(existing, bytes):
                existing = existing.decode()
            return existing.rstrip("/") == expected_norm[0][0]
        return False

    @staticmethod
    def torrent_announces(
        torrent_path: str,
        tracker_name_list: list,
        selected_tracker: str,
        release_name: str,
    ) -> bool:
        """True si les announces du .torrent ne correspondent pas (recréation ou patch)."""
        if not tracker_name_list:
            tracker_name_list = [selected_tracker]
        custom_console.bot_log(f"UPLOAD TO {tracker_name_list}")

        with open(torrent_path, "rb") as f:
            torrent_data = bencode2.bdecode(f.read())

        expected = build_tracker_announces(tracker_name_list, release_name)
        return not UserContent._announces_match(torrent_data, expected)

    @staticmethod
    def _correspond_au_disque(torrent_path: str, content: Media) -> bool:
        """Le .torrent est lisible et CHAQUE fichier qu'il liste est là, à la même taille.

        Le dossier peut contenir d'autres fichiers (.torrent, NFO…), mais le
        .torrent ne doit lister aucun .torrent : il pourrait porter un PID.
        """
        info = UserContent._lire_info(torrent_path)
        media = content.torrent_path
        if not info or not media or info[b"name"] != os.fsencode(content.torrent_name):
            return False
        racine = os.fsencode(media)
        fichiers = info.get(b"files")
        if fichiers is None:  # fichier seul
            attendus = [(racine, info.get(b"length"))]
        else:
            try:
                attendus = [(os.path.join(racine, *f[b"path"]), f[b"length"]) for f in fichiers]
                if any(f[b"path"][-1].lower().endswith(b".torrent") for f in fichiers):
                    return False
            except (KeyError, TypeError, IndexError):
                return False
        return bool(attendus) and all(
            os.path.isfile(chemin) and os.path.getsize(chemin) == taille
            for chemin, taille in attendus
        )

    @staticmethod
    def _perime(torrent_path: str, content: Media) -> bool:
        """Dossier modifié depuis ce .torrent : fichier ajouté, ou réécrit à la même taille.

        Un NFO en plus ne compte pas : l'outil peut l'avoir écrit après le calcul.
        Dans le doute : périmé, cela ne coûte qu'un nouveau calcul.
        """
        media = content.torrent_path
        try:
            fait_le = os.stat(torrent_path).st_mtime_ns
            info = UserContent._lire_info(torrent_path)
            if info.get(b"files") is None:
                listes = {os.fsencode(media)}
            else:
                listes = {os.path.join(os.fsencode(media), *f[b"path"]) for f in info[b"files"]}
            # ctime : fichier remplacé par un autre plus ancien
            if any(max(e.st_mtime_ns, e.st_ctime_ns) > fait_le for e in map(os.stat, listes)):
                return True
            if not os.path.isdir(media):
                return False
            # Même choix de fichiers que pour un .torrent neuf (« Mytorrent »)
            presents = torf.Torrent(path=media, exclude_globs=["*.torrent", "*.nfo"]).filepaths
            return any(os.path.normpath(os.fsencode(str(f))) not in listes for f in presents)
        except (OSError, torf.TorfError):
            return True

    @staticmethod
    def _find_existing_torrent_file(content: Media, archive_path: str) -> str | None:
        """Archive d'abord, puis .torrent dans le dossier média.

        Un fichier illisible (ancienne page HTML…) ou qui ne décrit plus les
        fichiers présents est ignoré : le .torrent sera recréé.
        """
        def utilisable(path: str) -> bool:
            return (os.path.isfile(path) and UserContent._correspond_au_disque(path, content)
                    and not UserContent._perime(path, content))

        if utilisable(archive_path):
            return archive_path
        media_dir = content.torrent_path
        if not media_dir or not os.path.isdir(media_dir):
            return None
        preferred = os.path.join(media_dir, f"{content.torrent_name}.torrent")
        if utilisable(preferred):
            return preferred
        for name in sorted(os.listdir(media_dir)):
            if name.lower().endswith(".torrent") and utilisable(os.path.join(media_dir, name)):
                return os.path.join(media_dir, name)
        return None

    @staticmethod
    def _ensure_archive_torrent(source_path: str, archive_path: str) -> str:
        if os.path.abspath(source_path) == os.path.abspath(archive_path):
            return archive_path
        os.makedirs(os.path.dirname(archive_path), exist_ok=True)
        # Une autre source n'est retenue que si l'archive est absente ou périmée
        shutil.copy2(source_path, archive_path)
        return archive_path

    @staticmethod
    def _patch_torrent_announces(torrent_path: str, announce_list: list[list[str]]) -> bool:
        """Met à jour announce / announce-list sans recalculer les pièces."""
        try:
            with open(torrent_path, "rb") as f:
                data = bencode2.bdecode(f.read())
            if not announce_list:
                return False
            avant = os.stat(torrent_path)
            encoded = [[url.encode() for url in tier] for tier in announce_list]
            data[b"announce"] = encoded[0][0]
            data[b"announce-list"] = encoded
            with open(torrent_path, "wb") as f:
                f.write(bencode2.bencode(data))
            UserContent._dater(torrent_path, avant.st_mtime_ns)
            return True
        except (OSError, ValueError, TypeError) as exc:
            custom_console.bot_warning_log(
                f"Impossible de mettre à jour les announces du torrent: {exc}"
            )
            return False

    @staticmethod
    def torrent(content: Media, tracker_name_list: list, selected_tracker: str, this_path: str) -> Mytorrent | None:
        """
        Réutilise un .torrent existant (archive ou dossier média) si possible.
        Ne relance le hash que si aucun fichier utilisable ou si le patch announce échoue.
        """
        if not tracker_name_list:
            tracker_name_list = [selected_tracker]

        source_path = UserContent._find_existing_torrent_file(content, this_path)
        if source_path:
            torrent_path = UserContent._ensure_archive_torrent(source_path, this_path)
            custom_console.bot_warning_log(
                f"\n<> Reusing the existing torrent file.. '{torrent_path}'\n"
            )

            if UserContent.torrent_announces(
                torrent_path=torrent_path,
                tracker_name_list=tracker_name_list,
                selected_tracker=selected_tracker,
                release_name=content.torrent_name,
            ):
                expected = build_tracker_announces(tracker_name_list, content.torrent_name)
                if UserContent._patch_torrent_announces(torrent_path, expected):
                    custom_console.bot_log(
                        "<> Tracker announces updated (piece hashes unchanged)\n"
                    )
                    return None
                custom_console.bot_warning_log(
                    "<> Announces mismatch — regenerating torrent (hash)…\n"
                )
                my_torrent = Mytorrent(
                    contents=content, meta=content.metainfo, trackers_list=tracker_name_list
                )
                return UserContent._calculer(my_torrent, torrent_path, True)
            return None

        my_torrent = Mytorrent(
            contents=content, meta=content.metainfo, trackers_list=tracker_name_list
        )
        # Une archive illisible ou périmée est recréée
        return UserContent._calculer(my_torrent, this_path, os.path.isfile(this_path))

    @staticmethod
    def _calculer(my_torrent: Mytorrent, chemin: str, remplacer: bool) -> Mytorrent | None:
        """Calcule et écrit. Date du début : un fichier modifié pendant le calcul rend le .torrent périmé."""
        debut = time.time_ns()
        my_torrent.hash()
        remplacer = remplacer and not UserContent._mettre_de_cote(chemin)
        if not my_torrent.write(overwrite=remplacer, full_path=chemin):
            return None
        UserContent._dater(chemin, debut)
        return my_torrent

    @staticmethod
    def _dater(chemin: str, date_ns: int) -> None:
        """Date lue par ``_perime()``. Refusée par certains montages : la date du jour reste."""
        try:
            os.utime(chemin, ns=(date_ns, date_ns))
        except OSError:
            pass

    @staticmethod
    def _mettre_de_cote(archive_path: str) -> bool:
        """Garde le .torrent remplacé : un envoi incertain ne se vérifie qu'avec celui qui est parti.

        Faux : illisible, ou renommage impossible (nom trop long) ; il sera simplement écrasé.
        """
        if not UserContent._lire_info(archive_path):
            return False
        try:
            os.rename(archive_path, f"{archive_path}.{time.time_ns()}")
        except OSError:
            return False
        return True

    @staticmethod
    def torrent_parti(archive_path: str, envoye_le: str) -> str:
        """L'archive telle qu'elle était au moment de l'envoi (``envoye_le``, date ISO)."""
        try:
            envoi = int(datetime.fromisoformat(envoye_le).timestamp() * 1e9)
            debut = os.path.basename(archive_path) + "."
            dates = [int(n[len(debut):]) for n in os.listdir(os.path.dirname(archive_path) or ".")
                     if n.startswith(debut) and n[len(debut):].isdecimal()]
        except (OSError, ValueError, TypeError):
            return archive_path
        suivantes = [d for d in dates if d > envoi]
        return f"{archive_path}.{min(suivantes)}" if suivantes else archive_path

    @staticmethod
    def is_duplicate(content: Media, tracker_name: str,  cli: argparse.Namespace) -> bool:
        """
           Search for a duplicate. Delta = config.SIZE_TH

           Args:
               cli: cli flags from the user
               content (Contents): The content object media
               tracker_name: The name of the tracker
           Returns:
               my_torrent object
        """
        duplicate = Duplicate(content=content, tracker_name=tracker_name, cli=cli)
        if duplicate.process():
            custom_console.bot_error_log(
                f"\n*** User chose to skip '{content.display_name}' ***\n"
            )
            custom_console.rule()
            return True
        else:
            return False

    @staticmethod
    def get_client() -> QbittorrentClient | TransmissionClient | None:
        """Le client configuré, connecté ; None si la connexion échoue."""

        client = QbittorrentClient()

        if config_settings.torrent_client_config.TORRENT_CLIENT.lower()=='qbittorrent':
            client = QbittorrentClient()
            connecte = client.connect()

        elif config_settings.torrent_client_config.TORRENT_CLIENT.lower()=='transmission':
            client = TransmissionClient()
            connecte = client.connect()

        elif config_settings.torrent_client_config.TORRENT_CLIENT.lower()=='rtorrent':
            client = RTorrentClient()
            connecte = client.connect()
        else:
            custom_console.bot_error_log(f"{UserContent.__class__.__name__} - "
                                         f" Invalid torrent client '{config_settings.torrent_client_config.TORRENT_CLIENT}'" )
            exit(1)

        return client if connecte is not None else None

    @staticmethod
    def _lire_info(torrent_path: str) -> dict | None:
        """Dictionnaire ``info`` d'un .torrent, ou None s'il est illisible."""
        try:
            with open(torrent_path, "rb") as f:
                info = bencode2.bdecode(f.read())[b"info"]
            return info if b"name" in info and b"pieces" in info else None
        except Exception:
            return None

    @staticmethod
    def _contenu(info: dict) -> tuple:
        """Ce que UNIT3D conserve du .torrent envoyé (il ne change que ``entropy``)."""
        fichiers = info.get(b"files")
        if fichiers is not None:
            fichiers = [(f[b"path"], f[b"length"]) for f in fichiers]
        return (info.get(b"name"), info.get(b"piece length"), info.get(b"pieces"),
                info.get(b"length"), fichiers)

    @staticmethod
    def recuperer_torrent(
        url: str,
        archive_path: str,
        *,
        api_token: str | None,
        headers: dict | None,
        comparer: bool,
        tracker_name: str | None,
        release_name: str,
        lever_429: bool = False,
    ) -> str | None:
        """Remplace l'archive par le .torrent du tracker, vérifié.

        Retourne None, ou la raison de l'échec : l'archive reste alors intacte.
        ``lever_429`` : un 429 lève ``TropDeRequetes``, sans nouvel essai.
        """
        envoye = UserContent._lire_info(archive_path) if comparer else None
        temporaire = None
        try:
            descripteur, temporaire = tempfile.mkstemp(
                suffix=".part", dir=os.path.dirname(archive_path) or "."
            )
            os.close(descripteur)
            info = None
            for essai in range(1, ESSAIS_TORRENT + 1):
                if download_torrent_from_url(url, temporaire, api_token=api_token, headers=headers,
                                             lever_429=lever_429):
                    info = UserContent._lire_info(temporaire)
                    if info:
                        break
                if essai < ESSAIS_TORRENT:
                    time.sleep(PAUSE_TORRENT * essai)
            if not info:
                return f"le .torrent du tracker n'a pas pu être téléchargé ({ESSAIS_TORRENT} essais)"
            if comparer and (not envoye or UserContent._contenu(info) != UserContent._contenu(envoye)):
                return PAS_LE_MEME

            if tracker_name and UserContent.torrent_announces(
                torrent_path=temporaire,
                tracker_name_list=[tracker_name],
                selected_tracker=tracker_name,
                release_name=release_name,
            ):
                expected = build_tracker_announces([tracker_name], release_name)
                UserContent._patch_torrent_announces(temporaire, expected)

            # mkstemp crée en 0600 : on garde les droits habituels de l'archive
            if os.path.exists(archive_path):
                shutil.copymode(archive_path, temporaire)
                UserContent._dater(temporaire, os.stat(archive_path).st_mtime_ns)
            else:
                os.chmod(temporaire, 0o644)
            os.replace(temporaire, archive_path)
            custom_console.bot_log(
                f"[Torrent] Downloaded torrent from tracker: #{url.rsplit('/', 1)[-1].split('.')[0]}"
            )
            return None
        finally:
            if temporaire and os.path.exists(temporaire):
                os.remove(temporaire)
